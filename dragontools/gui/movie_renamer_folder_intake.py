"""Read Renamer inputs in a worker and publish finished batches on the GUI thread."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSlot
from PyQt6.QtWidgets import QApplication

from ..core.path_syntax import is_video_file
from .drop_path_files import iter_video_files_in_folder
from .qt_receiver_state import receiver_is_alive
from .shutdown_worker_state import worker_is_running
from .utility_worker_start import owned_utility_start, start_utility_worker, utility_workers


class _RenamerFolderThread(QThread):
    def __init__(self, paths):
        super().__init__(QApplication.instance())
        self.setObjectName("Renamer: Ordner einlesen")
        self.paths = paths
        self.result = None
        self.error = ""

    def run(self) -> None:
        paths = []
        ignored = 0
        errors: list[OSError] = []
        try:
            for raw in self.paths:
                if self.isInterruptionRequested():
                    return
                path = Path(raw)
                try:
                    if path.is_dir():
                        files, skipped = iter_video_files_in_folder(
                            str(path), should_stop=self.isInterruptionRequested, on_error=errors.append,
                        )
                        paths.extend(files)
                        ignored += skipped
                    elif is_video_file(path):
                        paths.append(str(path))
                    else:
                        ignored += 1
                except OSError as exc:
                    errors.append(exc)
            if not self.isInterruptionRequested():
                self.result = (paths, ignored, len(errors))
        except Exception as exc:
            self.error = str(exc)


class MovieRenamerFolderIntake(QObject):
    def __init__(self, owner, view, on_loaded) -> None:
        super().__init__()
        self.owner = owner
        self.view = view
        self._on_loaded = on_loaded
        self.thread: _RenamerFolderThread | None = None
        self._pending: list[str] = []
        self._discard = False

    @property
    def busy(self) -> bool:
        return self.thread is not None or bool(self._pending)

    def add(self, paths: list[str]) -> None:
        if paths and receiver_is_alive(self.owner):
            self._pending.extend(paths)
            self._start()

    def cancel(self) -> None:
        self._pending.clear()
        self._discard = True
        self._utility_start_cancelled = True
        if self.thread is not None:
            self.thread.requestInterruption()

    def iter_shutdown_workers(self) -> tuple:
        return utility_workers(self, "thread")

    def shutdown(self) -> bool:
        self.cancel()
        return not worker_is_running(self.thread)

    def set_utility_running(self, running: bool) -> None:
        if receiver_is_alive(self.owner):
            setter = getattr(self.view, "set_intake_busy", None)
            if callable(setter):
                setter(running)

    def _append_log(self, message: str) -> None:
        if receiver_is_alive(self.owner):
            self.view.status_lbl.setText(message)

    @owned_utility_start("thread")
    def _start(self) -> None:
        if not self._pending:
            return
        paths, self._pending = self._pending, []
        self._discard = False
        thread = _RenamerFolderThread(paths)
        self.thread = thread
        thread.finished.connect(self._on_finished)
        self.set_utility_running(True)
        self.view.status_lbl.setText("Renamer liest Dateien und Ordner ein …")
        try:
            start_utility_worker(self, thread)
        except Exception:
            if not thread.isRunning():
                thread.deleteLater()
            raise

    @pyqtSlot()
    def _on_finished(self) -> None:
        self._complete(self.sender())

    def _complete(self, thread) -> None:
        if thread is None or thread is not self.thread:
            return
        if worker_is_running(thread):
            QTimer.singleShot(10, lambda: self._complete(thread))
            return

        discarded = self._discard
        result, error = thread.result, thread.error
        self.thread = None
        thread.deleteLater()
        if not receiver_is_alive(self.owner):
            self._pending.clear()
            return
        self.set_utility_running(self.busy)
        if not discarded and result is not None:
            self._on_loaded(*result)
        elif not discarded and error:
            self.view.status_lbl.setText(f"Einlesen fehlgeschlagen: {error}")
        self._start()
