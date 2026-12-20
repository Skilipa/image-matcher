"""Starts the desktop application."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from image_matcher.gui.main_window import MainWindow


def main(default_output: Path) -> int:
    app = QApplication(sys.argv)
    window = MainWindow(default_output)
    window.show()
    return app.exec()
