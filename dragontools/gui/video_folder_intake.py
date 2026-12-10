"""Read folders off the GUI thread and append discovered video files in batches."""
from pathlib import Path

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from ..core.path_syntax import normalize_user_path, path_compare_key, strip_long_path_prefix, to_long_path
from .video_file_input import append_video_path_item, walk_video_files


class _VideoPathScan(QThread):
    paths_found = pyqtSignal(object)

    def __init__(self, paths, extensions, already_added, *, reject_symlinks):
        super().__init__(QApplication.instance())
        self.setObjectName("Videoordner einlesen")
        self.paths = paths
        self.extensions = extensions
        self.seen = already_added
        self.reject_symlinks = reject_symlinks
        self.errors = 0
        self.cancelled = False

    def request_abort(self):
        self.cancelled = True
        self.requestInterruption()

    def _record_error(self, _error):
        self.errors += 1

    def _walk_path(self, raw):
        normalized = normalize_user_path(raw)
        if not normalized:
            return
        path = Path(to_long_path(normalized))
        if self.reject_symlinks and path.is_symlink():
            return
        if path.is_dir():
            yield from walk_video_files(
                str(path), extensions=self.extensions, should_stop=self.isInterruptionRequested,
                on_error=self._record_error, reject_symlinks=self.reject_symlinks,
            )
        elif path.suffix.lower() in self.extensions and path.is_file():
            yield str(path.resolve())

    def run(self):
        batch = []
        for raw in self.paths:
            if self.isInterruptionRequested():
                return
            try:
                for path in self._walk_path(raw):
                    path = normalize_user_path(strip_long_path_prefix(path))
                    key = path_compare_key(path)
                    if key in self.seen:
                        continue
                    self.seen.add(key)
                    batch.append(path)
                    if len(batch) == 128:
                        self.paths_found.emit(batch)
                        batch = []
            except (OSError, ValueError, RuntimeError) as exc:
                self._record_error(exc)
        if batch and not self.isInterruptionRequested():
            self.paths_found.emit(batch)


class VideoFolderIntake(QWidget):
    busy_changed = pyqtSignal(bool)

    def __init__(self, file_list, *, extensions, reject_symlinks=False):
        super().__init__(file_list.parentWidget())
        self.file_list = file_list
        self.extensions = frozenset(extensions)
        self.reject_symlinks = reject_symlinks
        self._worker = None
        self._pending = []
        self._added = 0
        self._errors = 0
        self._cancelled = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel(self)
        self.cancel_button = QPushButton("Einlesen abbrechen", self)
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.status, 1)
        row.addWidget(self.cancel_button)
        self.hide()

    @property
    def busy(self):
        return self._worker is not None

    def add(self, paths):
        if not paths:
            return
        self._pending.extend(paths)
        if not self.busy:
            self._added = self._errors = 0
            self._cancelled = False
            self._start()
            self.busy_changed.emit(True)

    def _start(self):
        paths, self._pending = self._pending, []
        known = {
            path_compare_key(self.file_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self.file_list.count())
        }
        worker = self._worker = _VideoPathScan(paths, self.extensions, known, reject_symlinks=self.reject_symlinks)
        worker.paths_found.connect(self._append)
        worker.finished.connect(self._finished)
        worker.finished.connect(worker.deleteLater)
        self.status.setText(f"Lese Dateien ein … {self._added} hinzugefügt")
        self.cancel_button.show()
        self.cancel_button.setEnabled(True)
        self.show()
        worker.start()

    def _append(self, paths):
        if self._cancelled or self._worker.cancelled:
            return
        for path in paths:
            append_video_path_item(self.file_list, path)
        self._added += len(paths)
        self.status.setText(f"Lese Dateien ein … {self._added} hinzugefügt")

    def cancel(self):
        self._pending.clear()
        if self._worker is not None:
            self._cancelled = True
            self._worker.request_abort()
            self.cancel_button.setEnabled(False)

    def _finished(self):
        worker, self._worker = self._worker, None
        self._errors += worker.errors
        self._cancelled = self._cancelled or worker.cancelled
        if self._pending and not self._cancelled:
            self._start()
            return
        self._pending.clear()
        prefix = "Einlesen abgebrochen" if self._cancelled else "Einlesen beendet"
        errors = f" · {self._errors} Lesefehler" if self._errors else ""
        self.status.setText(f"{prefix} · {self._added} hinzugefügt{errors}")
        self.cancel_button.hide()
        self.busy_changed.emit(False)

    def iter_shutdown_workers(self):
        return (self._worker,) if self._worker is not None else ()
