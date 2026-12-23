"""Rank candidates by how likely they are to contain the target picture."""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import shutil
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from image_matcher.config import MatchingConfig
from image_matcher.errors import ConfigurationError, ImageMatcherError
from image_matcher.data_collection.profile_source import load_candidates
from image_matcher.data_collection.web_source import collect_web_pictures
from image_matcher.data_collection.instagram_source import (
    StatusCallback,
    collect_instagram_followers,
)
from image_matcher.image_processing.comparison import (
    ImageSignature,
    compare_candidate_file,
    compute_signature,
)
from image_matcher.image_processing.loader import load_image
from image_matcher.models import (
    CandidateBatch,
    CandidateProfile,
    ComparisonResult,
    ComparisonStatus,
    RunSummary,
    ShortlistEntry,
)
from image_matcher.utils.file_manager import create_run_directory, safe_file_name
from image_matcher.utils.logger import run_logging

logger = logging.getLogger(__name__)

StartCallback = Callable[[int, int, CandidateProfile], None]
"""Called before each candidate with (number, total, candidate)."""
ProgressCallback = Callable[[int, int, ComparisonResult], None]
"""Called after each candidate with (done, total, result)."""

_MAX_DEFAULT_WORKERS = 8
"""Each worker holds a decoded picture in memory, so very large ones add up."""


def default_workers() -> int:
    """Return how many pictures to compare at once on this computer."""
    return min(os.cpu_count() or 1, _MAX_DEFAULT_WORKERS)


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """Everything a user interface has to supply for one search."""

    target: Path
    candidates: Path | None
    """A folder/CSV; unused with profile_link or web_search."""
    output: Path
    config: MatchingConfig = MatchingConfig()
    keep_fraction: float = 0.05
    limit: int | None = None
    profile_link: str = ""
    """When set, collect visible follower records from this Instagram profile."""
    browser_profile: Path | None = None
    """Folder that keeps the Instagram login; ``None`` asks for it every time."""
    web_search: str = ""
    """When set, download pictures for these words, or from this web page."""
    workers: int | None = None
    """Pictures compared at the same time; ``None`` chooses from the processor."""


def search(
    request: SearchRequest,
    log_handler: logging.Handler,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    on_start: StartCallback | None = None,
    on_status: StatusCallback | None = None,
) -> RunSummary:
    """Check the inputs, create a run folder and compare every candidate.

    Raises ``ImageMatcherError`` or ``OSError`` if the inputs cannot be used.
    Local inputs are checked before anything is created.
    """
    target = load_target(request.target, request.config)
    batch = None
    if request.profile_link and request.web_search:
        raise ImageMatcherError("Use a profile link or an internet search, not both.")
    if not request.profile_link and not request.web_search:
        if request.candidates is None:
            raise ImageMatcherError(
                "Choose a local candidate folder/CSV, an internet search or an "
                "Instagram profile URL."
            )
        batch = load_candidates(request.candidates)
        if request.limit is not None:
            del batch.candidates[request.limit :]
        if not batch.candidates:
            raise ImageMatcherError(f"No pictures found in {request.candidates}")
    run_dir = create_run_directory(request.output)
    with run_logging(run_dir / "run.log", log_handler):
        logger.info("Target: %s", request.target)
        if batch is None:
            try:
                batch = _collect(request, run_dir / "pictures", cancel, on_status)
            except ImageMatcherError as exc:
                logger.error("Collection stopped: %s", exc)
                logger.debug("Details", exc_info=True)
                raise
            if not batch.candidates:
                for problem in batch.problems:
                    logger.error("%s", problem)
                raise ImageMatcherError(
                    "None of the pictures could be downloaded. "
                    f"The first problem was: {batch.problems[0]}"
                )
        else:
            logger.info("Candidates: %s", request.candidates)
        return run(
            target,
            batch,
            run_dir,
            request.config,
            request.keep_fraction,
            on_progress,
            cancel,
            on_start,
            request.workers,
        )


def _collect(
    request: SearchRequest,
    folder: Path,
    cancel: threading.Event | None,
    on_status: StatusCallback | None,
) -> CandidateBatch:
    """Download the pictures to search."""
    if request.web_search:
        logger.info("Searching the internet for: %s", request.web_search)
        return collect_web_pictures(
            request.web_search,
            folder,
            cancel=cancel,
            limit=request.limit,
            on_status=on_status,
        )
    logger.info("Collecting followers from: %s", request.profile_link)
    return collect_instagram_followers(
        request.profile_link,
        folder,
        cancel=cancel,
        limit=request.limit,
        on_status=on_status,
        browser_profile=request.browser_profile,
    )


def load_target(path: Path | str, config: MatchingConfig) -> ImageSignature:
    """Load the target, raising ``ImageMatcherError`` if it cannot be searched for."""
    target = compute_signature(load_image(path, config).pixels, config)
    if target.is_blank:
        raise ImageMatcherError(f"{path} is blank, so there is nothing to search for")
    return target


def rank_results(results: list[ComparisonResult]) -> list[ComparisonResult]:
    """Order completed results from most to least likely.

    Potential matches come first because pHash and ORB can find copies, such as
    rotated ones, that score low on alignment.
    """
    completed = [r for r in results if r.status is ComparisonStatus.COMPLETED]

    def key(result: ComparisonResult) -> tuple[bool, float]:
        score = result.alignment_score
        return bool(result.is_potential_match), -1.0 if score is None else score

    return sorted(completed, key=key, reverse=True)


def run(
    target: ImageSignature,
    batch: CandidateBatch,
    run_dir: Path,
    config: MatchingConfig,
    keep_fraction: float = 0.05,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    on_start: StartCallback | None = None,
    workers: int | None = None,
) -> RunSummary:
    """Compare every candidate and write the results into ``run_dir``.

    ``workers`` pictures are compared at the same time. Results are still reported
    and written in the order of the candidates, and callbacks run on this thread.

    Writes ``results.jsonl`` as it goes, then ``ranked.csv`` and a ``shortlist``
    folder holding copies of the best ``keep_fraction`` of the images. If
    ``cancel`` is set, it stops and ranks what was finished.
    """
    if not 0 < keep_fraction <= 1:
        raise ConfigurationError("keep_fraction must be above 0 and at most 1")
    workers = default_workers() if workers is None else workers
    if workers < 1:
        raise ConfigurationError("workers must be at least 1")
    for problem in batch.problems:
        logger.warning("Skipped record: %s", problem)

    total = len(batch.candidates)
    logger.info("Run started with %d candidates, %d at a time", total, workers)
    results: list[ComparisonResult] = []
    cancelled = False
    # Decoding, resizing and matching run outside Python's global lock, so threads
    # are enough to use every core.
    pool = ThreadPoolExecutor(workers, thread_name_prefix="compare")
    waiting = iter(batch.candidates)
    pending = deque()

    def submit_next() -> None:
        candidate = next(waiting, None)
        if candidate is not None:
            pending.append(pool.submit(_compare, candidate, target, config))

    try:
        # Only a few pictures ahead, so stopping is quick.
        for _ in range(2 * workers):
            submit_next()
        with (run_dir / "results.jsonl").open("w", encoding="utf-8") as file:
            for number, candidate in enumerate(batch.candidates, start=1):
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    logger.warning("Cancelled after %d of %d", len(results), total)
                    break
                if on_start is not None:
                    on_start(number, total, candidate)
                result = pending.popleft().result()
                submit_next()
                results.append(result)
                file.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n")
                file.flush()
                if on_progress is not None:
                    on_progress(len(results), total, result)
    finally:
        pool.shutdown(cancel_futures=True)

    ranked = rank_results(results)
    keep = math.ceil(len(ranked) * keep_fraction)
    by_id = {candidate.candidate_id: candidate for candidate in batch.candidates}
    _write_ranking(run_dir / "ranked.csv", ranked, by_id)
    _copy_shortlist(run_dir / "shortlist", ranked[:keep], by_id)

    summary = RunSummary(
        run_dir=run_dir,
        received=total + len(batch.problems),
        skipped=len(batch.problems),
        processed=len(ranked),
        failed=len(results) - len(ranked),
        potential_matches=sum(bool(r.is_potential_match) for r in ranked),
        shortlisted=[ShortlistEntry(by_id[r.candidate_id], r) for r in ranked[:keep]],
        cancelled=cancelled,
    )
    logger.info(
        "Run finished: %d processed, %d failed, %d skipped, %d shortlisted",
        summary.processed,
        summary.failed,
        summary.skipped,
        keep,
    )
    return summary


def _compare(
    candidate: CandidateProfile, target: ImageSignature, config: MatchingConfig
) -> ComparisonResult:
    try:
        result = compare_candidate_file(
            candidate.candidate_id, candidate.image_path, target, config
        )
    except Exception as exc:
        # An unforeseen problem with one picture must not end a long run.
        logger.exception("Unexpected error on %s", candidate.candidate_id)
        return ComparisonResult(
            candidate_id=candidate.candidate_id,
            status=ComparisonStatus.FAILED,
            error=f"Unexpected {type(exc).__name__}: {exc}",
        )
    if result.status is ComparisonStatus.FAILED:
        logger.warning("%s failed: %s", candidate.candidate_id, result.error)
    else:
        logger.debug("Compared %s", result)
    return result


def _write_ranking(
    path: Path, ranked: list[ComparisonResult], by_id: dict[str, CandidateProfile]
) -> None:
    # The byte-order mark makes Excel read accented names correctly.
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "rank",
                "username",
                "profile_url",
                "alignment_score",
                "potential_match",
                "phash_distance",
                "orb_good_matches",
                "image_path",
            ]
        )
        for rank, result in enumerate(ranked, start=1):
            candidate = by_id[result.candidate_id]
            score = result.alignment_score
            writer.writerow(
                [
                    rank,
                    candidate.label,
                    candidate.profile_url,
                    "" if score is None else f"{score:.3f}",
                    result.is_potential_match,
                    result.phash_distance,
                    result.orb_good_matches,
                    candidate.image_path,
                ]
            )


def _copy_shortlist(
    folder: Path, ranked: list[ComparisonResult], by_id: dict[str, CandidateProfile]
) -> None:
    """Copy images named by rank, so a file browser shows the best ones first."""
    folder.mkdir()
    for rank, result in enumerate(ranked, start=1):
        candidate = by_id[result.candidate_id]
        suffix = candidate.image_path.suffix
        name = f"{rank:04}_{safe_file_name(candidate.label)}{suffix}"
        try:
            shutil.copyfile(candidate.image_path, folder / name)
        except OSError as exc:
            logger.warning("Could not copy %s: %s", candidate.image_path, exc)
