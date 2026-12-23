"""The application window."""

from __future__ import annotations

import logging
import os
import time
from collections import deque
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from image_matcher.config import PHASH_BITS, MatchingConfig
from image_matcher.data_collection.instagram_source import BROWSER_PROFILE, forget_login
from image_matcher.engine import SearchRequest, default_workers
from image_matcher.gui.worker import SearchWorker, make_thumbnail
from image_matcher.models import RunSummary, ShortlistEntry

_IMAGE_FILTER = "Pictures (*.jpg *.jpeg *.png *.webp *.bmp *.gif)"
_PICTURE_BOX = 170
_MAX_LOG_LINES = 5000


def clean_profile_link(text: str) -> str:
    """Return a plain Instagram profile URL, or raise ``ValueError``.

    Anything after the username is dropped, including tracking parameters.
    """
    text = text.strip()
    if not text:
        return ""
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").removeprefix("www.")
    names = [piece for piece in parts.path.split("/") if piece]
    if parts.scheme not in ("http", "https") or host != "instagram.com" or not names:
        raise ValueError(
            "The profile link should look like https://www.instagram.com/username/"
        )
    return f"https://www.instagram.com/{names[0]}/"


def format_seconds(seconds: float) -> str:
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes else f"{seconds} s"


class PictureBox(QLabel):
    """A fixed-size frame that shows one picture."""

    def __init__(self, placeholder: str) -> None:
        super().__init__(placeholder)
        self._placeholder = placeholder
        self.setFixedSize(_PICTURE_BOX, _PICTURE_BOX)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setFrameShape(QLabel.Shape.StyledPanel)

    def show_image(self, image: QImage | None) -> None:
        if image is None:
            self.clear()  # setText("") alone can leave the old picture visible
            self.setText(self._placeholder)
            return
        self.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.size() - QSize(6, 6),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class MainWindow(QMainWindow):
    def __init__(self, default_output: Path) -> None:
        super().__init__()
        self.setWindowTitle("Image Matcher")
        self.resize(1100, 760)
        self._worker: SearchWorker | None = None
        self._summary: RunSummary | None = None
        self._log_records: deque[tuple[int, str]] = deque(maxlen=_MAX_LOG_LINES)
        self._started_at = 0.0
        self._close_when_done = False

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(self._build_settings(default_output))
        left_layout.addWidget(self._build_advanced())
        left_layout.addStretch()

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(self._build_progress())
        right_layout.addWidget(self._build_tabs(), stretch=1)

        splitter = QSplitter()
        # Scrolls instead of squeezing the settings together on short screens.
        left_scroll = QScrollArea()
        left_scroll.setWidget(left)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(left.sizeHint().width() + 20)
        splitter.addWidget(left_scroll)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        self.setCentralWidget(splitter)
        self._set_running(False)

    # --- Building the window -------------------------------------------------

    def _build_settings(self, default_output: Path) -> QGroupBox:
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("The picture you are looking for")
        self.target_edit.editingFinished.connect(self._update_target_preview)
        self.target_preview = PictureBox("No picture chosen")
        self.candidates_edit = QLineEdit()
        self.candidates_edit.setPlaceholderText("Optional: local folder of pictures, or a CSV list")
        self.output_edit = QLineEdit(str(default_output))
        self.link_edit = QLineEdit()
        self.link_edit.setPlaceholderText("https://www.instagram.com/username/")

        self.web_edit = QLineEdit()
        self.web_edit.setPlaceholderText("Words such as Eiffel Tower, or a website address")
        self.web_edit.setToolTip(
            "Words are searched on Wikipedia, Wikimedia Commons and Openverse. "
            "From a website, only the pictures on that one page are taken."
        )

        self.stay_check = QCheckBox("Stay logged in")
        self.stay_check.setChecked(True)
        self.stay_check.setToolTip(
            f"Keeps the Instagram login in {BROWSER_PROFILE}, separate from your own "
            "browser. Anyone using this Windows account could use it."
        )
        link_note = QLabel(
            "With a link, Chrome opens, waits while you log in, then reads the followers "
            "and their pictures. Local pictures are then ignored. Instagram's terms forbid "
            "automated collection, so your account could be restricted."
        )
        link_note.setWordWrap(True)

        self.keep_spin = QSpinBox()
        self.keep_spin.setRange(1, 100)
        self.keep_spin.setValue(5)
        self.keep_spin.setSuffix(" %")
        self.keep_hint = QLabel()
        self.keep_spin.valueChanged.connect(self._update_keep_hint)
        self._update_keep_hint()

        box = QGroupBox("Search")
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.addRow(
            "Picture to find",
            self._row(self.target_edit, self._button("Browse…", self._browse_target)),
        )
        form.addRow(self.target_preview)
        form.addRow(
            "Local pictures (optional)",
            self._row(
                self.candidates_edit,
                self._button("Folder…", self._browse_candidate_folder),
                self._button("CSV…", self._browse_candidate_csv),
            ),
        )
        form.addRow("Internet search (optional)", self.web_edit)
        form.addRow(
            "Profile link (optional)",
            self._row(self.link_edit, self._button("Open", self._open_profile)),
        )
        form.addRow(self._row(self.stay_check, self._button("Forget login", self._forget_login)))
        form.addRow(link_note)
        form.addRow(
            "Save results in",
            self._row(self.output_edit, self._button("Browse…", self._browse_output)),
        )
        form.addRow("Keep the best", self._row(self.keep_spin, self.keep_hint))
        self.settings_box = box
        return box

    def _build_advanced(self) -> QGroupBox:
        defaults = MatchingConfig()
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 1_000_000)
        self.limit_spin.setSpecialValueText("No limit")
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(0, os.cpu_count() or 1)
        self.workers_spin.setSpecialValueText(f"Automatic ({default_workers()})")
        self.workers_spin.setToolTip(
            "How many pictures are compared at the same time, one per processor core. "
            "Fewer leaves more of the computer free for other programs."
        )
        self.alignment_spin = QDoubleSpinBox()
        self.alignment_spin.setRange(0.05, 1.0)
        self.alignment_spin.setSingleStep(0.01)
        self.alignment_spin.setValue(defaults.alignment_min_score)
        self.phash_spin = QSpinBox()
        self.phash_spin.setRange(0, PHASH_BITS)
        self.phash_spin.setValue(defaults.phash_max_distance)
        self.orb_spin = QSpinBox()
        self.orb_spin.setRange(1, 1000)
        self.orb_spin.setValue(defaults.orb_min_good_matches)

        tip = "Decides which pictures get a likely-match tick and are listed first."
        for spin in (self.alignment_spin, self.phash_spin, self.orb_spin):
            spin.setToolTip(tip)

        box = QGroupBox("Advanced")
        form = QFormLayout(box)
        form.addRow("Check at most", self.limit_spin)
        form.addRow("Processor cores to use", self.workers_spin)
        form.addRow("Alignment score at least", self.alignment_spin)
        form.addRow("pHash distance at most", self.phash_spin)
        form.addRow("ORB matches at least", self.orb_spin)
        self.advanced_box = box
        return box

    def _build_progress(self) -> QGroupBox:
        self.current_preview = PictureBox("")
        self.stage_label = QLabel("Choose the pictures, then press Start.")
        self.stage_label.setWordWrap(True)
        font = self.stage_label.font()
        font.setPointSize(font.pointSize() + 3)
        self.stage_label.setFont(font)
        self.current_label = QLabel()
        self.current_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.counts_label = QLabel()
        self.start_button = self._button("Start", self.start)
        self.start_button.setDefault(True)
        self.stop_button = self._button("Stop", self.stop)

        details = QVBoxLayout()
        details.addWidget(self.stage_label)
        details.addWidget(self.current_label)
        details.addWidget(self.progress_bar)
        details.addWidget(self.counts_label)
        details.addStretch()
        details.addWidget(self._row(self.start_button, self.stop_button))

        box = QGroupBox("Progress")
        layout = QHBoxLayout(box)
        layout.addWidget(self.current_preview, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(details, stretch=1)
        return box

    def _build_tabs(self) -> QTabWidget:
        self.results_list = QListWidget()
        self.results_list.setViewMode(QListView.ViewMode.IconMode)
        self.results_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.results_list.setMovement(QListView.Movement.Static)
        self.results_list.setIconSize(QSize(130, 130))
        self.results_list.setGridSize(QSize(160, 190))
        self.results_list.setWordWrap(True)
        self.results_list.itemActivated.connect(self._open_result)
        self.open_shortlist_button = self._button(
            "Open shortlist folder", lambda: self._open_output("shortlist")
        )
        self.open_ranking_button = self._button(
            "Open full ranking", lambda: self._open_output("ranked.csv")
        )
        note = QLabel(
            "Best first; double-click to open. A high rank means similar pixels, "
            "not proof of who is shown."
        )
        note.setWordWrap(True)
        results = QWidget()
        results_layout = QVBoxLayout(results)
        results_layout.addWidget(note)
        results_layout.addWidget(self.results_list, stretch=1)
        results_layout.addWidget(
            self._row(self.open_shortlist_button, self.open_ranking_button)
        )

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(_MAX_LOG_LINES)
        self.level_combo = QComboBox()
        self.level_combo.addItem("Everything", logging.INFO)
        self.level_combo.addItem("Warnings and errors", logging.WARNING)
        self.level_combo.addItem("Errors only", logging.ERROR)
        self.level_combo.currentIndexChanged.connect(self._refresh_log)
        self.open_log_button = self._button(
            "Open log file", lambda: self._open_output("run.log")
        )
        log = QWidget()
        log_layout = QVBoxLayout(log)
        log_layout.addWidget(self._row(self.level_combo, self.open_log_button))
        log_layout.addWidget(self.log_view)

        self.tabs = QTabWidget()
        self.tabs.addTab(results, "Shortlist")
        self.tabs.addTab(log, "Log")
        return self.tabs

    @staticmethod
    def _button(text: str, action) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(lambda: action())
        return button

    @staticmethod
    def _row(*widgets: QWidget) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            layout.addWidget(widget)
        if not isinstance(widgets[0], QLineEdit):
            layout.addStretch()
        return row

    # --- Choosing files ------------------------------------------------------

    def _browse_target(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Picture to find", self.target_edit.text(), _IMAGE_FILTER
        )
        if path:
            self.target_edit.setText(path)
            self._update_target_preview()

    def _browse_candidate_folder(self) -> None:
        self._browse_folder(self.candidates_edit, "Pictures to search")

    def _browse_candidate_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "CSV list of pictures", self.candidates_edit.text(), "CSV (*.csv)"
        )
        if path:
            self.candidates_edit.setText(path)

    def _browse_output(self) -> None:
        self._browse_folder(self.output_edit, "Save results in")

    def _browse_folder(self, edit: QLineEdit, title: str) -> None:
        path = QFileDialog.getExistingDirectory(self, title, edit.text())
        if path:
            edit.setText(path)

    def _update_target_preview(self) -> None:
        text = self.target_edit.text().strip()
        image = None
        if text:
            image = make_thumbnail(Path(text), MatchingConfig(), _PICTURE_BOX)
        self.target_preview.show_image(image)

    def _update_keep_hint(self) -> None:
        fewer = 100 / self.keep_spin.value()
        self.keep_hint.setText(f"about {fewer:.3g}x fewer pictures to look at")

    def _open_profile(self) -> None:
        try:
            link = clean_profile_link(self.link_edit.text())
        except ValueError as exc:
            self._show_problem(str(exc))
            return
        if link:
            QDesktopServices.openUrl(QUrl(link))

    def _forget_login(self) -> None:
        try:
            removed = forget_login()
        except OSError as exc:
            self._show_problem(
                f"The login could not be removed. Close the program's Chrome window "
                f"and try again. ({exc})"
            )
            return
        self.stage_label.setText(
            "The saved login was removed." if removed else "There is no saved login."
        )

    # --- Running -------------------------------------------------------------

    def build_request(self) -> SearchRequest:
        """Read the form, raising ``ValueError`` if something is missing."""
        fields = {
            "the picture to find": self.target_edit,
            "where to save the results": self.output_edit,
        }
        for name, edit in fields.items():
            if not edit.text().strip():
                raise ValueError(f"Please choose {name}.")
        profile_link = clean_profile_link(self.link_edit.text())
        candidate_text = self.candidates_edit.text().strip()
        web_search = self.web_edit.text().strip()
        if profile_link and web_search:
            raise ValueError("Please use an internet search or a profile link, not both.")
        if not profile_link and not web_search and not candidate_text:
            raise ValueError(
                "Please choose the pictures to search, or enter an internet search "
                "or a profile link."
            )
        return SearchRequest(
            target=Path(self.target_edit.text().strip()),
            candidates=Path(candidate_text) if candidate_text else None,
            output=Path(self.output_edit.text().strip()),
            config=replace(
                MatchingConfig(),
                alignment_min_score=self.alignment_spin.value(),
                phash_max_distance=self.phash_spin.value(),
                orb_min_good_matches=self.orb_spin.value(),
            ),
            keep_fraction=self.keep_spin.value() / 100,
            limit=self.limit_spin.value() or None,
            profile_link=profile_link,
            web_search=web_search,
            workers=self.workers_spin.value() or None,
            browser_profile=BROWSER_PROFILE if self.stay_check.isChecked() else None,
        )

    def start(self) -> None:
        if self._worker is not None:
            return
        try:
            request = self.build_request()
        except ValueError as exc:
            self._show_problem(str(exc))
            return
        self._summary = None
        self.results_list.clear()
        self._log_records.clear()
        self.log_view.clear()
        self.counts_label.clear()
        self.current_label.clear()
        self.current_preview.show_image(None)
        self.progress_bar.setRange(0, 0)  # moving bar until the total is known
        self.stage_label.setText(
            "Collecting Instagram followers…"
            if request.profile_link
            else "Searching the internet…"
            if request.web_search
            else "Reading the list of pictures…"
        )
        self._started_at = time.monotonic()

        worker = SearchWorker(request, self)
        worker.picture_started.connect(self._on_picture_started)
        worker.status_changed.connect(self._on_status_changed)
        worker.preview_ready.connect(self.current_preview.show_image)
        worker.progressed.connect(self._on_progressed)
        worker.logged.connect(self._on_logged)
        worker.succeeded.connect(self._on_succeeded)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(self._on_thread_finished)
        self._worker = worker
        self._set_running(True)
        worker.start()

    def stop(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self.stop_button.setEnabled(False)
            self.stage_label.setText("Stopping collection or comparison…")

    def _on_status_changed(self, message: str) -> None:
        if self.stop_button.isEnabled():
            self.stage_label.setText(message)

    def _on_picture_started(self, number: int, total: int, label: str) -> None:
        if number == 1:
            # Time spent logging in must not distort the time-left estimate.
            self._started_at = time.monotonic()
        if self.stop_button.isEnabled():
            self.stage_label.setText(f"Checking picture {number} of {total}")
        self.current_label.setText(label)

    def _on_progressed(self, done: int, total: int, matches: int, failed: int) -> None:
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)
        text = f"Likely matches: {matches}   Unreadable: {failed}"
        if done < total:
            elapsed = time.monotonic() - self._started_at
            left = format_seconds(elapsed / done * (total - done))
            text += f"   Time left: about {left}"
        else:
            self.stage_label.setText("Preparing the shortlist…")
        self.counts_label.setText(text)

    def _on_succeeded(self, summary: RunSummary, thumbnails: list) -> None:
        self._summary = summary
        for index, entry in enumerate(summary.shortlisted):
            thumbnail = thumbnails[index] if index < len(thumbnails) else None
            self._add_result(index + 1, entry, thumbnail)
        kept = len(summary.shortlisted)
        verb = "Stopped early" if summary.cancelled else "Finished"
        self.stage_label.setText(
            f"{verb}: {summary.processed} pictures checked, {kept} worth a look"
        )
        elapsed = format_seconds(time.monotonic() - self._started_at)
        self.current_label.setText(f"Took {elapsed}. Saved in {summary.run_dir}")
        self.counts_label.setText(
            f"Likely matches: {summary.potential_matches}   "
            f"Unreadable: {summary.failed}   Bad records: {summary.skipped}"
        )
        # The last picture checked would look like the answer if left here.
        self.current_preview.show_image(None)
        self.tabs.setCurrentIndex(0)

    def _add_result(
        self, rank: int, entry: ShortlistEntry, thumbnail: QImage | None
    ) -> None:
        result = entry.result
        score = "no score"
        if result.alignment_score is not None:
            score = f"{result.alignment_score:.2f}"
        mark = " ✓ likely match" if result.is_potential_match else ""
        item = QListWidgetItem(f"{rank}. {entry.candidate.label}\n{score}{mark}")
        item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
        if thumbnail is not None:
            item.setIcon(QIcon(QPixmap.fromImage(thumbnail)))
        item.setData(Qt.ItemDataRole.UserRole, str(entry.candidate.image_path))
        source = entry.candidate.profile_url
        source_line = f"From: {source}\n" if source else ""
        item.setToolTip(
            f"{entry.candidate.image_path}\n{source_line}"
            f"Alignment score: {score} (1 is identical)\n"
            f"pHash distance: {result.phash_distance} (0 is identical)\n"
            f"ORB matches: {result.orb_good_matches}"
        )
        self.results_list.addItem(item)

    def _on_failed(self, message: str) -> None:
        self.stage_label.setText("The search could not run")
        self.current_label.setText(message)
        if not self._close_when_done:
            self._show_problem(message)

    def _on_thread_finished(self) -> None:
        if self.progress_bar.maximum() == 0:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
        self._worker.deleteLater()
        self._worker = None
        self._set_running(False)
        if self._close_when_done:
            self.close()

    def _set_running(self, running: bool) -> None:
        self.settings_box.setEnabled(not running)
        self.advanced_box.setEnabled(not running)
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        for button in (
            self.open_shortlist_button,
            self.open_ranking_button,
            self.open_log_button,
        ):
            button.setEnabled(self._summary is not None)

    def closeEvent(self, event) -> None:
        if self._worker is None:
            event.accept()
            return
        # Let the search end properly, then close.
        self._close_when_done = True
        self.stop()
        event.ignore()

    # --- Log and results -----------------------------------------------------

    def _on_logged(self, level: int, text: str) -> None:
        self._log_records.append((level, text))
        if level >= self.level_combo.currentData():
            self.log_view.appendPlainText(text)

    def _refresh_log(self) -> None:
        minimum = self.level_combo.currentData()
        self.log_view.setPlainText(
            "\n".join(text for level, text in self._log_records if level >= minimum)
        )

    def _open_result(self, item: QListWidgetItem) -> None:
        self._open_path(Path(item.data(Qt.ItemDataRole.UserRole)))

    def _open_output(self, name: str) -> None:
        if self._summary is not None:
            self._open_path(self._summary.run_dir / name)

    @staticmethod
    def _open_path(path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _show_problem(self, message: str) -> None:
        QMessageBox.warning(self, "Image Matcher", message)
