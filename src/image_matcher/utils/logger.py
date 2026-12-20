"""Per-run logging to a file and one other destination."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOGGER_NAME = "image_matcher"


@contextmanager
def run_logging(log_file: Path, extra_handler: logging.Handler) -> Iterator[None]:
    """Log to ``log_file`` and ``extra_handler`` (a console or window) during a run."""
    logger = logging.getLogger(LOGGER_NAME)
    previous_level = logger.level
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    logger.setLevel(logging.DEBUG)
    for handler in (file_handler, extra_handler):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    try:
        yield
    finally:
        for handler in (file_handler, extra_handler):
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(previous_level)
