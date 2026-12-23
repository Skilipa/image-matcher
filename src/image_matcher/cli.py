"""Command-line interface."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from dataclasses import replace
from pathlib import Path

from image_matcher import engine
from image_matcher.config import MatchingConfig
from image_matcher.errors import ImageMatcherError


def _percentage(text: str) -> float:
    value = float(text)
    if not 0 < value <= 100:
        raise argparse.ArgumentTypeError("must be above 0 and at most 100")
    return value


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Shrink a pile of pictures to the few most like a target picture.",
        epilog="A high rank means similar pixels. It does not prove who is shown.",
    )
    parser.add_argument("target", type=Path, help="picture to look for")
    parser.add_argument(
        "candidates",
        type=Path,
        nargs="?",
        help="folder of pictures, or a username,image_path CSV",
    )
    parser.add_argument(
        "--web",
        metavar="TEXT",
        help="instead of a folder: words to search for on Wikipedia, Wikimedia Commons "
        "and Openverse, or the address of a web page to take pictures from",
    )
    parser.add_argument("-o", "--output", type=Path, default=Path("results"))
    parser.add_argument(
        "-k",
        "--keep",
        type=_percentage,
        default=5,
        metavar="PERCENT",
        help="share of the pile to shortlist (default: 5, which is 20x fewer)",
    )
    parser.add_argument("--limit", type=_positive_int, help="check at most this many")
    parser.add_argument(
        "--workers",
        type=_positive_int,
        metavar="N",
        help="pictures compared at the same time "
        f"(default: {engine.default_workers()} on this computer)",
    )
    parser.add_argument("--alignment-min-score", type=float)
    parser.add_argument("--phash-max-distance", type=int)
    parser.add_argument("--orb-min-good-matches", type=int)
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # names may not fit the console encoding
            stream.reconfigure(errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    args.web = (args.web or "").strip()
    if bool(args.candidates) == bool(args.web):
        parser.error("give either a folder or CSV of pictures, or --web")
    overrides = {
        name: value
        for name in ("alignment_min_score", "phash_max_distance", "orb_min_good_matches")
        if (value := getattr(args, name)) is not None
    }
    console = logging.StreamHandler()
    console.setLevel(logging.DEBUG if args.verbose else logging.WARNING)

    # Ctrl+C finishes the pictures being compared and still ranks what was done.
    cancel = threading.Event()
    previous_handler = signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        request = engine.SearchRequest(
            target=args.target,
            candidates=args.candidates,
            output=args.output,
            config=replace(MatchingConfig(), **overrides),
            keep_fraction=args.keep / 100,
            limit=args.limit,
            web_search=args.web,
            workers=args.workers,
        )
        summary = engine.search(request, console, _show_progress, cancel, None, _show_status)
    except (ImageMatcherError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    finally:
        signal.signal(signal.SIGINT, previous_handler)

    kept = len(summary.shortlisted)
    print(f"\nChecked {summary.processed} pictures", end="")
    print(f" ({summary.failed} unreadable, {summary.skipped} bad records).")
    if kept:
        print(f"Shortlist: {kept}, which is {summary.processed / kept:.0f}x fewer to look at.")
        for rank, entry in enumerate(summary.shortlisted[:10], start=1):
            print(f"  {rank:>2}. {entry.candidate.label}")
    print(f"Pictures, best first: {summary.run_dir / 'shortlist'}")
    print(f"Full ranking:         {summary.run_dir / 'ranked.csv'}")
    return 130 if summary.cancelled else 0


def _show_status(message: str) -> None:
    print(f"  {message}", flush=True)


def _show_progress(done: int, total: int, _result: object) -> None:
    if done % 50 == 0 or done == total:
        print(f"  {done}/{total}", flush=True)
