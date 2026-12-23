import csv
import json
import logging
import threading

import pytest
from PIL import Image

from image_matcher import engine
from image_matcher.data_collection.profile_source import load_candidates
from image_matcher.errors import ConfigurationError, ImageMatcherError
from image_matcher.models import CandidateBatch, ComparisonResult, ComparisonStatus
from image_matcher.utils.file_manager import create_run_directory, safe_file_name
from synthetic import make_avatar, make_scene


@pytest.fixture
def folder(tmp_path):
    """Twenty pictures, of which person_07 is the one behind the avatar."""
    path = tmp_path / "candidates"
    path.mkdir()
    for seed in range(20):
        make_scene(seed, (300, 400)).save(path / f"person_{seed:02}.png")
    return path


@pytest.fixture
def target(tmp_path, config):
    path = tmp_path / "avatar.png"
    make_avatar(make_scene(7, (300, 400))).save(path)
    return engine.load_target(path, config)


@pytest.fixture
def run_dir(tmp_path):
    return create_run_directory(tmp_path / "results")


def test_right_picture_is_ranked_first(folder, target, run_dir, config):
    summary = engine.run(target, load_candidates(folder), run_dir, config, 0.10)
    assert summary.shortlisted[0].candidate.label == "person_07"
    assert len(summary.shortlisted) == 2
    copies = sorted(p.name for p in (run_dir / "shortlist").iterdir())
    assert len(copies) == 2
    assert copies[0] == "0001_person_07.png"
    with (run_dir / "ranked.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 20
    assert rows[0]["username"] == "person_07"
    assert rows[0]["profile_url"] == ""  # a local file has no profile


def test_bad_images_are_counted_and_do_not_stop_the_run(
    folder, target, run_dir, config, caplog
):
    (folder / "broken.jpg").write_bytes(b"not an image")
    batch = load_candidates(folder)
    batch.problems.append("line 9: no username")
    summary = engine.run(target, batch, run_dir, config)
    assert (summary.received, summary.skipped) == (22, 1)
    assert (summary.processed, summary.failed) == (20, 1)
    assert "broken.jpg failed" in caplog.text
    assert "line 9" in caplog.text
    lines = (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert len(records) == 21
    assert [r["candidate_id"] for r in records if r["status"] == "failed"] == ["broken.jpg"]


def test_unexpected_error_on_one_picture_is_contained(
    folder, target, run_dir, config, monkeypatch
):
    real = engine.compare_candidate_file

    def flaky(candidate_id, *args):
        if candidate_id == "person_03.png":
            raise RuntimeError("surprise")
        return real(candidate_id, *args)

    monkeypatch.setattr(engine, "compare_candidate_file", flaky)
    summary = engine.run(target, load_candidates(folder), run_dir, config)
    assert (summary.processed, summary.failed) == (19, 1)


def test_cancel_stops_and_ranks_finished_work(folder, target, run_dir, config):
    cancel = threading.Event()

    def stop_after_eight(done, total, result):
        assert total == 20
        if done == 8:
            cancel.set()

    summary = engine.run(
        target, load_candidates(folder), run_dir, config, 0.5, stop_after_eight, cancel
    )
    assert summary.cancelled
    assert summary.processed == 8
    assert summary.shortlisted[0].candidate.label == "person_07"


def test_empty_batch(target, run_dir, config):
    summary = engine.run(target, CandidateBatch([]), run_dir, config)
    assert summary.processed == 0
    assert summary.shortlisted == []


def test_flagged_results_come_first_then_score():
    def result(name, score, match):
        return ComparisonResult(
            name,
            ComparisonStatus.COMPLETED,
            alignment_score=score,
            is_potential_match=match,
        )

    failed = ComparisonResult("failed", ComparisonStatus.FAILED)
    ranked = engine.rank_results(
        [
            result("blank", None, None),
            result("low", 0.2, False),
            failed,
            result("high", 0.6, False),
            result("rotated", 0.1, True),
        ]
    )
    assert [r.candidate_id for r in ranked] == ["rotated", "high", "low", "blank"]


def test_blank_target_is_rejected(tmp_path, config):
    path = tmp_path / "blank.png"
    Image.new("RGB", (100, 100), "red").save(path)
    with pytest.raises(ImageMatcherError, match="blank"):
        engine.load_target(path, config)


@pytest.mark.parametrize("fraction", [0, 1.5])
def test_bad_keep_fraction(target, run_dir, config, fraction):
    with pytest.raises(ConfigurationError):
        engine.run(target, CandidateBatch([]), run_dir, config, fraction)


def test_run_directories_are_never_reused(tmp_path):
    assert len({create_run_directory(tmp_path / "out") for _ in range(3)}) == 3


@pytest.mark.parametrize(
    ("text", "expected"),
    [("ana.b-c_1", "ana.b-c_1"), ("../../evil", "evil"), ("a/b:c", "a_b_c"), ("..", "unnamed")],
)
def test_safe_file_name(text, expected):
    assert safe_file_name(text) == expected


def test_start_is_reported_before_each_result(folder, target, run_dir, config):
    events = []
    engine.run(
        target,
        load_candidates(folder),
        run_dir,
        config,
        on_start=lambda number, total, c: events.append(("start", number, c.candidate_id)),
        on_progress=lambda done, total, r: events.append(("done", done, r.candidate_id)),
    )
    assert events[:3] == [
        ("start", 1, "person_00.png"),
        ("done", 1, "person_00.png"),
        ("start", 2, "person_01.png"),
    ]
    assert len(events) == 40


def test_unusable_local_input_creates_nothing(tmp_path):
    avatar = tmp_path / "avatar.png"
    make_avatar(make_scene(7)).save(avatar)
    request = engine.SearchRequest(avatar, tmp_path / "missing", tmp_path / "out")
    with pytest.raises(ImageMatcherError):
        engine.search(request, logging.NullHandler())
    assert not (tmp_path / "out").exists()


def test_order_and_results_do_not_depend_on_workers(folder, target, tmp_path, config):
    (folder / "person_05.png").write_bytes(b"not an image")

    def run_with(workers):
        events = []
        summary = engine.run(
            target,
            load_candidates(folder),
            create_run_directory(tmp_path / f"out{workers}"),
            config,
            on_start=lambda number, total, c: events.append((number, c.candidate_id)),
            on_progress=lambda done, total, r: events.append((done, r)),
            workers=workers,
        )
        written = (summary.run_dir / "results.jsonl").read_text(encoding="utf-8")
        return events, written

    assert run_with(6) == run_with(1)


def test_callbacks_run_on_the_calling_thread(folder, target, run_dir, config):
    threads = set()

    def note(*_):
        threads.add(threading.get_ident())

    engine.run(
        target,
        load_candidates(folder),
        run_dir,
        config,
        on_progress=note,
        on_start=note,
        workers=4,
    )
    assert threads == {threading.get_ident()}


def test_failing_callback_stops_the_workers(folder, target, run_dir, config):
    def fail(*_):
        raise RuntimeError("window closed")

    with pytest.raises(RuntimeError, match="window closed"):
        engine.run(
            target, load_candidates(folder), run_dir, config, on_progress=fail, workers=4
        )
    assert not [t for t in threading.enumerate() if t.name.startswith("compare")]


def test_bad_worker_count(target, run_dir, config):
    with pytest.raises(ConfigurationError):
        engine.run(target, CandidateBatch([]), run_dir, config, workers=0)
