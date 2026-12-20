"""Runs a search on a background thread and reports to the window by signals."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from image_matcher import engine
from image_matcher.config import MatchingConfig
from image_matcher.errors import ImageLoadError, ImageMatcherError
from image_matcher.image_processing.loader import load_image

logger = logging.getLogger(__name__)

PREVIEW_SIZE = 200
_PREVIEW_INTERVAL_SECONDS = 0.2
_MAX_THUMBNAILS = 200


def make_thumbnail(path: Path, config: MatchingConfig, size: int) -> QImage | None:
    """Load a small copy through the normal checks, or ``None`` if unreadable."""
    try:
        pixels = load_image(path, config).pixels
    except ImageLoadError:
        return None
    pixels.thumbnail((size, size))
    image = QImage(
        pixels.tobytes(),
        pixels.width,
        pixels.height,
        pixels.width * 3,
        QImage.Format.Format_RGB888,
    )
    return image.copy()  # QImage does not keep the bytes alive by itself


class _SignalHandler(logging.Handler):
    """Forwards log records to the window."""

    def __init__(self, signal) -> None:
        super().__init__(logging.INFO)
        self._signal = signal

    def emit(self, record: logging.LogRecord) -> None:
        self._signal.emit(record.levelno, self.format(record))


class SearchWorker(QThread):
    picture_started = Signal(int, int, str)
    """Number, total and label of the picture being checked."""
    preview_ready = Signal(QImage)
    status_changed = Signal(str)
    """What is happening before pictures are compared, such as waiting for a login."""
    progressed = Signal(int, int, int, int)
    """Done, total, potential matches, failed."""
    logged = Signal(int, str)
    succeeded = Signal(object, list)
    """The RunSummary and one thumbnail (or None) per shortlisted picture."""
    failed = Signal(str)

    def __init__(self, request: engine.SearchRequest, parent=None) -> None:
        super().__init__(parent)
        self._request = request
        self._cancel = threading.Event()
        self._matches = 0
        self._failures = 0
        self._last_preview = 0.0

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            summary = engine.search(
                self._request,
                _SignalHandler(self.logged),
                self._on_progress,
                self._cancel,
                self._on_start,
                self.status_changed.emit,
            )
            thumbnails = [
                self._thumbnail(entry.candidate.image_path)
                for entry in summary.shortlisted[:_MAX_THUMBNAILS]
            ]
        except (ImageMatcherError, OSError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            logger.exception("The search stopped unexpectedly")
            self.failed.emit(f"Unexpected {type(exc).__name__}: {exc}")
        else:
            self.succeeded.emit(summary, thumbnails)

    def _thumbnail(self, path: Path) -> QImage | None:
        return make_thumbnail(path, self._request.config, PREVIEW_SIZE)

    def _on_start(self, number, total, candidate) -> None:
        self.picture_started.emit(number, total, candidate.label)
        # Showing every picture would slow the search and flicker.
        now = time.monotonic()
        if now - self._last_preview >= _PREVIEW_INTERVAL_SECONDS:
            self._last_preview = now
            image = self._thumbnail(candidate.image_path)
            if image is not None:
                self.preview_ready.emit(image)

    def _on_progress(self, done, total, result) -> None:
        self._matches += bool(result.is_potential_match)
        self._failures += result.error is not None
        self.progressed.emit(done, total, self._matches, self._failures)
