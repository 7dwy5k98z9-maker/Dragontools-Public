"""Batch tab for adding HDR10+ and Dolby Vision 8.1 to HEVC video."""

from pathlib import Path
from datetime import datetime
from uuid import uuid4

from PyQt6.QtCore import Qt, QTime
from PyQt6.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QProgressBar, QPushButton, QSpinBox, QTimeEdit, QVBoxLayout, QWidget,
)

from ..core.settings_access import app_qsettings, settings_int, settings_text
from ..core.hdr10plus_profile_edit import HDR10PLUS_REGENERATE, HDR10PLUS_REMOVE, HDR10PLUS_TO_B
from ..core.settings_conversion import (
    DEFAULT_HDR10PLUS_TARGET_NITS, SET_KEY_HDR10PLUS_ANALYSIS_WIDTH, SET_KEY_HDR10PLUS_PROFILE,
    SET_KEY_HDR10PLUS_TARGET_NITS,
)
from ..core.tool_paths import get_tool_paths
from ..worker.hdr_metadata_thread import HDRMetadataThread
from .conversion_progress_display import eta_text, phase_progress_text
from .conversion_move_schedule import ConversionMoveSchedule, MoveTiming, next_move_time
from .conversion_scheduled_storage import make_scheduled_run
from .convert_widget_paths import ConvertWidgetTargetPathService
from .utility_worker_start import connect_owned_signal, owned_utility_start, start_utility_worker, utility_workers
from .video_folder_intake import VideoFolderIntake
from .video_file_input import VideoDropListWidget, add_video_paths_to_list


_RESULT_ROLE = Qt.ItemDataRole.UserRole + 1
_VIDEO_EXTENSIONS = frozenset({".mkv", ".mp4"})


class HDRMetadataWidget(QWidget):
    def __init__(self, parent=None, *, on_move_scheduled=None):
        super().__init__(parent)
        self._worker = None
        self._active_phases = {}
        self._on_move_scheduled = on_move_scheduled
        root = QVBoxLayout(self)
        hint = QLabel("HDR10+ und Dolby Vision 8.1 zu HEVC-HDR-Dateien in MKV oder MP4 hinzufügen. Video und Audio werden kopiert.")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.files = VideoDropListWidget(self, on_paths_dropped=self._scan_paths)
        self.files.setAlternatingRowColors(True)
        root.addWidget(self.files, 1)
        self._intake = VideoFolderIntake(self.files, extensions=_VIDEO_EXTENSIONS, reject_symlinks=True)
        root.addWidget(self._intake)

        file_actions = QHBoxLayout()
        self.add_files = QPushButton("➕ Dateien")
        self.add_folder = QPushButton("📁 Ordner")
        self.remove_files = QPushButton("➖ Entfernen")
        self.clear_files = QPushButton("🗑️ Leeren")
        self.add_files.clicked.connect(self._choose_files)
        self.add_folder.clicked.connect(self._choose_folder)
        self.remove_files.clicked.connect(self._remove_selected)
        self.clear_files.clicked.connect(self._clear_files)
        for button in (self.add_files, self.add_folder, self.remove_files, self.clear_files):
            file_actions.addWidget(button)
        file_actions.addStretch()
        root.addLayout(file_actions)

        settings = app_qsettings()
        self.options = QWidget(self)
        form = QFormLayout(self.options)
        self.mode = QComboBox()
        self.mode.addItem("HDR10+", (True, False))
        self.mode.addItem("Dolby Vision 8.1", (False, True))
        self.mode.addItem("HDR10+ und Dolby Vision 8.1", (True, True))
        self.mode.addItem("HDR10+ entfernen", HDR10PLUS_REMOVE)
        self.mode.addItem("HDR10+ auf Profil B umstellen", HDR10PLUS_TO_B)
        self.mode.addItem("HDR10+ neu analysieren", HDR10PLUS_REGENERATE)
        form.addRow("Metadaten", self.mode)
        self.profile = QComboBox()
        self.profile.addItem("Profil A · Szenenstatistik", "A")
        self.profile.addItem("Profil B · Szenenstatistik und Tonwertkurve", "B")
        profile = settings_text(settings, SET_KEY_HDR10PLUS_PROFILE, "A", allowed=("A", "B", "a", "b")).upper()
        self.profile.setCurrentIndex(self.profile.findData(profile))
        form.addRow("HDR10+-Profil", self.profile)
        self.target = QSpinBox()
        self.target.setRange(1, 10000)
        self.target.setSuffix(" Nits")
        self.target.setValue(settings_int(
            settings, SET_KEY_HDR10PLUS_TARGET_NITS, DEFAULT_HDR10PLUS_TARGET_NITS, minimum=1, maximum=10000,
        ))
        form.addRow("Referenzhelligkeit für Profil B", self.target)
        self.width = QComboBox()
        self.width.addItem("Standard (256 Pixel)", 256)
        self.width.addItem("Fein (512 Pixel)", 512)
        width = settings_int(settings, SET_KEY_HDR10PLUS_ANALYSIS_WIDTH, 256)
        self.width.setCurrentIndex(max(0, self.width.findData(width)))
        form.addRow("Bildanalyse", self.width)
        self.output = QComboBox()
        self.output.addItem("Separate Datei neben dem Original", False)
        self.output.addItem("Original nach Prüfung ersetzen", True)
        self.output.setToolTip("Beim Ersetzen übernimmt der geprüfte Remux den bisherigen Dateinamen.")
        form.addRow("Ausgabe", self.output)
        self.move_timing = QComboBox()
        self.move_timing.addItem("Deaktiviert", "")
        self.move_timing.addItem("Nach jeder fertigen Datei", MoveTiming.EACH.value)
        self.move_timing.addItem("Nach Abschluss aller Dateien", MoveTiming.ALL.value)
        self.move_timing.addItem("Zur Uhrzeit", MoveTiming.AT_TIME.value)
        form.addRow("Verschieben", self.move_timing)
        self.move_time = QTimeEdit(QTime(3, 0))
        self.move_time.setDisplayFormat("HH:mm")
        form.addRow("Lokale Uhrzeit", self.move_time)
        self.move_destination = QWidget()
        destination = QHBoxLayout(self.move_destination)
        destination.setContentsMargins(0, 0, 0, 0)
        self.move_target = QLineEdit()
        self.move_target.setPlaceholderText("Leer lassen für die H.265-Verschieberegeln")
        destination.addWidget(self.move_target)
        browse_target = QPushButton("Ordner wählen")
        browse_target.clicked.connect(self._choose_move_target)
        destination.addWidget(browse_target)
        form.addRow("Verschiebeziel", self.move_destination)
        if settings is not None:
            self._restore_options(settings)
        self.move_timing.currentIndexChanged.connect(self._update_move_fields)
        self._update_move_fields()
        self.mode.currentIndexChanged.connect(self._update_profile_fields)
        self.profile.currentIndexChanged.connect(self._update_profile_fields)
        self._update_profile_fields()
        root.addWidget(self.options)

        self.progress = QProgressBar()
        self.phase_progress = QProgressBar()
        self.phase_progress.setVisible(False)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        root.addWidget(self.progress)
        root.addWidget(self.phase_progress)
        root.addWidget(self.log, 1)
        actions = QHBoxLayout()
        self.start_button = QPushButton("Metadaten bearbeiten")
        self.retry_button = QPushButton("Fehlgeschlagene erneut starten")
        self.abort_button = QPushButton("Abbrechen")
        self.abort_button.setEnabled(False)
        self.retry_button.setEnabled(False)
        self.start_button.clicked.connect(lambda: self._start())
        self.retry_button.clicked.connect(lambda: self._start(retry_failed=True))
        self.abort_button.clicked.connect(self._abort)
        self.files.model().rowsRemoved.connect(self._update_retry_button)
        self._intake.busy_changed.connect(self._intake_busy_changed)
        actions.addWidget(self.start_button)
        actions.addWidget(self.retry_button)
        actions.addWidget(self.abort_button)
        actions.addStretch()
        root.addLayout(actions)

    def _restore_options(self, settings):
        for key, combo in (("mode", self.mode), ("profile", self.profile), ("width", self.width),
                           ("output", self.output), ("move_timing", self.move_timing)):
            setting = f"hdr_metadata/{key}"
            combo.setCurrentIndex(settings_int(settings, setting, combo.currentIndex(),
                                               minimum=0, maximum=combo.count() - 1))
            combo.currentIndexChanged.connect(lambda index, name=setting: settings.setValue(name, index))
        target_key = "hdr_metadata/target_nits"
        self.target.setValue(settings_int(settings, target_key, self.target.value(), minimum=1, maximum=10000))
        self.target.valueChanged.connect(lambda value: settings.setValue(target_key, value))
        clock = QTime.fromString(settings_text(settings, "hdr_metadata/move_time", "03:00"), "HH:mm")
        if clock.isValid():
            self.move_time.setTime(clock)
        self.move_time.timeChanged.connect(
            lambda value: settings.setValue("hdr_metadata/move_time", value.toString("HH:mm")))
        self.move_target.setText(settings_text(settings, "hdr_metadata/move_target", ""))
        self.move_target.textChanged.connect(lambda value: settings.setValue("hdr_metadata/move_target", value))

    def _append_log(self, text):
        self.log.appendPlainText(text)

    def _show_phase(self, event):
        item = self._file_row(event.path)
        if item is None or item.data(_RESULT_ROLE) is not None:
            return
        self._active_phases[event.path] = event
        item.setText(f"{phase_progress_text(event)} · {Path(event.path).name}")
        self._update_phase_progress()

    def _update_phase_progress(self):
        if not self._active_phases:
            self.phase_progress.hide()
            return
        event = next(iter(self._active_phases.values()))
        caption = phase_progress_text(event)
        if len(self._active_phases) > 1:
            caption = f"{Path(event.path).name} · {caption}"
        self.phase_progress.setFormat(caption)
        self.phase_progress.setValue(event.percent or 0)
        remaining = eta_text(event.eta)
        self.phase_progress.setToolTip(f"Restdauer Bildanalyse: ca. {remaining}" if remaining else "")
        self.phase_progress.setVisible(True)

    def _file_processed(self, index):
        self.progress.setValue(index)
        if index == self.progress.maximum():
            self._active_phases.clear()
            self._update_phase_progress()

    def _file_row(self, path):
        for index in range(self.files.count()):
            item = self.files.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == path:
                return item
        return None

    def _show_outcome(self, path, status, details):
        self._active_phases.pop(path, None)
        self._update_phase_progress()
        item = self._file_row(path)
        if item is not None:
            item.setData(_RESULT_ROLE, status)
            item.setText(f"{status} · {Path(path).name}")
            item.setToolTip(f"{path}\n{details}" if details else path)

    def _update_retry_button(self):
        failed = any(self.files.item(i).data(_RESULT_ROLE) == "Fehler" for i in range(self.files.count()))
        self.retry_button.setEnabled(self._worker is None and not self._intake.busy and failed)

    def _intake_busy_changed(self, busy):
        self.start_button.setEnabled(not busy and self._worker is None)
        self._update_retry_button()

    def _add_paths(self, paths):
        if self._intake.busy:
            self._scan_paths(paths)
            return
        files = [path for path in paths if Path(path).is_file() and not Path(path).is_symlink()]
        add_video_paths_to_list(self.files, files, extensions=_VIDEO_EXTENSIONS)

    def _scan_paths(self, paths):
        if self._worker is None:
            self._intake.add(paths)

    def _choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Videodateien wählen", "", "Video (*.mkv *.mp4)")
        self._add_paths(paths)

    def _choose_folder(self):
        target = QFileDialog.getExistingDirectory(self, "Videoordner wählen")
        if target:
            self._scan_paths([target])

    def _clear_files(self):
        self._intake.cancel()
        self.files.clear()

    def _remove_selected(self):
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))

    def _update_profile_fields(self):
        mode = self.mode.currentData()
        analyze_hdrplus = mode == HDR10PLUS_REGENERATE or isinstance(mode, tuple) and mode[0]
        self.profile.setEnabled(analyze_hdrplus)
        self.width.setEnabled(analyze_hdrplus or mode == (False, True))
        self.target.setEnabled(mode == HDR10PLUS_TO_B or analyze_hdrplus and self.profile.currentData() == "B")

    def _choose_move_target(self):
        target = QFileDialog.getExistingDirectory(self, "Verschiebeziel wählen", self.move_target.text())
        if target:
            self.move_target.setText(target)

    def _update_move_fields(self):
        timing = self.move_timing.currentData()
        self.move_destination.setEnabled(bool(timing))
        self.move_time.setEnabled(timing == MoveTiming.AT_TIME.value)

    def _move_plan(self):
        selected = self.move_timing.currentData()
        if not selected:
            return None, ""
        timing = MoveTiming(selected)
        deadline = next_move_time(datetime.now(), self.move_time.time().toPyTime()) if timing == MoveTiming.AT_TIME else None
        target = self.move_target.text().strip()
        if target:
            path = Path(target)
            if not path.is_dir():
                raise ValueError("Bitte einen erreichbaren Ordner als Verschiebeziel wählen.")
            target = str(path.resolve())
            paths = dict.fromkeys(("tv", "anime", "film"), target)
        else:
            paths = ConvertWidgetTargetPathService(default_codec="h265", settings=app_qsettings()).get_target_paths()
        run = make_scheduled_run(f"hdr_{uuid4().hex}", "h265", ConversionMoveSchedule(timing, deadline), paths)
        return run, target

    @owned_utility_start("_worker")
    def _start(self, *, retry_failed=False):
        if self._intake.busy:
            return
        rows = [self.files.item(i) for i in range(self.files.count())]
        if retry_failed:
            rows = [item for item in rows if item.data(_RESULT_ROLE) == "Fehler"]
        paths = [item.data(Qt.ItemDataRole.UserRole) for item in rows]
        if not paths:
            self._append_log("Bitte mindestens eine Videodatei hinzufügen.")
            return
        mode = self.mode.currentData()
        hdrplus_edit = mode if isinstance(mode, str) else None
        hdr10plus, dv81 = mode if isinstance(mode, tuple) else (False, False)
        move_run, move_target = self._move_plan()
        self.progress.setRange(0, len(paths))
        self.progress.setValue(0)
        self.log.clear()
        worker = self._worker = HDRMetadataThread(
            paths, tools=get_tool_paths(), hdr10plus=hdr10plus, dv81=dv81,
            encoder_options={
                "hdr10plus_profile": self.profile.currentData(),
                "hdr10plus_target_nits": self.target.value(),
                "hdr10plus_analysis_width": self.width.currentData(),
            },
            replace_original=bool(self.output.currentData()), move_run=move_run,
            move_target=move_target, hdrplus_edit=hdrplus_edit, parent=self,
        )
        connect_owned_signal(self, "_worker", worker, worker.progress, self._file_processed)
        connect_owned_signal(self, "_worker", worker, worker.file_outcome, self._show_outcome)
        connect_owned_signal(self, "_worker", worker, worker.worker_event, self._show_phase)
        connect_owned_signal(self, "_worker", worker, worker.log_line, self._append_log)
        if self._on_move_scheduled is not None:
            connect_owned_signal(self, "_worker", worker, worker.move_scheduled, self._on_move_scheduled)
        connect_owned_signal(self, "_worker", worker, worker.finished, self._finished)
        for item, path in zip(rows, paths):
            item.setData(_RESULT_ROLE, None)
            item.setText(Path(path).name)
            item.setToolTip(path)
        self.set_utility_running(True)
        start_utility_worker(self, worker)

    def set_utility_running(self, running):
        for control in (self.files, self.add_files, self.add_folder, self.remove_files, self.clear_files, self.options, self.start_button):
            control.setEnabled(not running)
        self.abort_button.setEnabled(running)
        self._update_retry_button()

    def iter_shutdown_workers(self):
        return utility_workers(self, "_worker") + self._intake.iter_shutdown_workers()

    def _abort(self):
        if self._worker is not None:
            self.abort_button.setEnabled(False)
            self._worker.request_abort()

    def _finished(self):
        worker, self._worker = self._worker, None
        self._active_phases.clear()
        self._update_phase_progress()
        self.set_utility_running(False)
        worker.deleteLater()
