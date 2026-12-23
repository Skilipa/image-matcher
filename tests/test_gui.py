import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from image_matcher.data_collection.instagram_source import BROWSER_PROFILE
from image_matcher.gui import main_window
from image_matcher.gui.main_window import (
    MainWindow,
    clean_profile_link,
    format_seconds,
)
from synthetic import make_avatar, make_scene


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    """A window with valid choices; problems are collected, not shown."""
    pictures = tmp_path / "pictures"
    pictures.mkdir()
    for seed in range(20):
        make_scene(seed, (300, 400)).save(pictures / f"p{seed:02}.png")
    target = tmp_path / "avatar.png"
    make_avatar(make_scene(4, (300, 400))).save(target)

    window = MainWindow(tmp_path / "out")
    window.problems = []
    monkeypatch.setattr(window, "_show_problem", window.problems.append)
    window.target_edit.setText(str(target))
    window.candidates_edit.setText(str(pictures))
    window.show()
    yield window
    if window._worker is not None:
        window._worker.cancel()
        wait_until(app, lambda: window._worker is None)
    window.close()


def wait_until(app, condition, timeout=30):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        app.processEvents()
        time.sleep(0.002)


def run_search(app, window):
    window.start()
    assert window._worker is not None
    wait_until(app, lambda: window._worker is None)


def test_search_shows_progress_and_ranked_results(app, window, tmp_path):
    (tmp_path / "pictures" / "broken.jpg").write_bytes(b"nope")
    seen, previews = [], []
    window.start()
    window._worker.picture_started.connect(lambda *args: seen.append(args))
    window._worker.preview_ready.connect(previews.append)
    assert not window.start_button.isEnabled()
    assert window.stop_button.isEnabled()
    wait_until(app, lambda: window._worker is None)

    assert len(seen) == 21
    assert seen[1] == (2, 21, "p00")
    assert previews
    assert window.progress_bar.value() == window.progress_bar.maximum() == 21
    assert "20 pictures checked" in window.stage_label.text()
    assert "Unreadable: 1" in window.counts_label.text()
    first = window.results_list.item(0)
    assert first.text().startswith("1. p04")
    assert not first.icon().isNull()
    assert window.current_preview.pixmap().isNull()
    assert window.start_button.isEnabled()
    assert window.open_shortlist_button.isEnabled()
    assert window.problems == []


def test_stop_keeps_finished_work_and_allows_a_new_search(app, window):
    window.start()
    window._worker.progressed.connect(
        lambda done, *_: window.stop() if done == 5 else None
    )
    wait_until(app, lambda: window._worker is None)
    assert "Stopped early" in window.stage_label.text()
    assert 5 <= window.progress_bar.value() < 20
    run_search(app, window)
    assert "Finished: 20" in window.stage_label.text()


def test_closing_during_a_search_stops_it_first(app, window):
    window.start()
    window.close()
    assert window.isVisible()
    wait_until(app, lambda: not window.isVisible())
    assert window._worker is None


@pytest.mark.parametrize("field", ["target_edit", "candidates_edit", "output_edit"])
def test_missing_choice_is_explained(window, field):
    getattr(window, field).clear()
    window.start()
    assert window._worker is None
    assert window.problems[0].startswith("Please choose")


def test_unusable_input_is_explained_and_window_recovers(app, window, tmp_path):
    window.target_edit.setText(str(tmp_path / "missing.png"))
    run_search(app, window)
    assert "not found" in window.problems[0]
    assert window.start_button.isEnabled()
    assert window.progress_bar.maximum() == 1


def test_settings_reach_the_request(window):
    window.keep_spin.setValue(10)
    window.limit_spin.setValue(7)
    window.phash_spin.setValue(3)
    window.link_edit.setText("instagram.com/someone")
    request = window.build_request()
    assert request.keep_fraction == 0.10
    assert request.limit == 7
    assert request.workers is None
    window.workers_spin.setValue(1)
    assert window.build_request().workers == 1
    assert request.config.phash_max_distance == 3
    assert request.profile_link == "https://www.instagram.com/someone/"
    assert request.browser_profile == BROWSER_PROFILE
    window.stay_check.setChecked(False)
    assert window.build_request().browser_profile is None


def test_internet_search_reaches_the_request(window):
    window.candidates_edit.clear()
    window.web_edit.setText(" eiffel tower ")
    assert window.build_request().web_search == "eiffel tower"
    window.link_edit.setText("instagram.com/someone")
    with pytest.raises(ValueError, match="not both"):
        window.build_request()


def test_forget_login_reports_what_happened(window, monkeypatch):
    def blocked():
        raise OSError("in use")

    for outcome, text in ((lambda: True, "removed"), (lambda: False, "no saved login")):
        monkeypatch.setattr(main_window, "forget_login", outcome)
        window._forget_login()
        assert text in window.stage_label.text()
    monkeypatch.setattr(main_window, "forget_login", blocked)
    window._forget_login()
    assert "could not be removed" in window.problems[0]


def test_log_filter(app, window, tmp_path):
    (tmp_path / "pictures" / "broken.jpg").write_bytes(b"nope")
    run_search(app, window)
    assert "Run started" in window.log_view.toPlainText()
    window.level_combo.setCurrentIndex(1)
    text = window.log_view.toPlainText()
    assert "broken.jpg failed" in text
    assert "Run started" not in text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ""),
        ("https://www.instagram.com/ana/?igsh=abc", "https://www.instagram.com/ana/"),
        (" instagram.com/ana ", "https://www.instagram.com/ana/"),
    ],
)
def test_profile_link_is_cleaned(text, expected):
    assert clean_profile_link(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/ana",
        "https://instagram.com",
        "file:///C:/x",
        "notinstagram.com/a",
    ],
)
def test_other_links_are_rejected(text):
    with pytest.raises(ValueError):
        clean_profile_link(text)


def test_format_seconds():
    assert format_seconds(59.6) == "1 min 0 s"
    assert format_seconds(8) == "8 s"
