"""Own a simulator run, from capturing GUI options to displaying its results."""
from copy import deepcopy

from PyQt6.QtCore import QObject, Qt, pyqtSlot
from PyQt6.QtWidgets import QMessageBox, QProgressDialog

from ..worker.batch_rule_test import BatchRuleTestWorker
from .batch_preflight_dialog import BatchPreflightDialog


class BatchRuleTestController(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._worker = None
        self._progress = None
        self._present_result = None

    def start(self, files, *, title, filesystem_checks, enqueue_paths=None):
        if self._worker is not None:
            if not self._worker.abort_requested:
                self._progress.raise_()
            return
        owner = self._owner
        paths = list(files)
        options = {
            "codec": owner.default_codec,
            "file_overrides": deepcopy({path: owner._state.file_overrides.get(path) for path in paths}),
            "planned_targets": deepcopy({path: owner._state.planned_targets.get(path) for path in paths}),
            "subtitle_rules": deepcopy(owner.get_subtitle_rules()),
            "overwrite_original": owner.over_cb.isChecked(),
            "filesystem_checks": filesystem_checks,
            "tools": owner.tools,
        }
        preview_options = deepcopy(owner.rule_test_preview_options(probe_generator=False))
        worker = BatchRuleTestWorker(paths, options, preview_options, self)
        self._worker = worker
        self._present_result = lambda rows: self._show_result(rows, title, enqueue_paths)
        progress = QProgressDialog("Mediendateien werden geprüft …", "Abbrechen", 0, len(paths), owner)
        self._progress = progress
        progress.setWindowTitle(title)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.canceled.connect(self.shutdown)
        worker.progress.connect(self._set_progress)
        worker.log_line.connect(owner._log)
        worker.finished.connect(self._finished)
        try:
            worker.start()
        except RuntimeError as exc:
            worker.error = str(exc)
            self._finished()
            return
        progress.show()

    @pyqtSlot(int)
    def _set_progress(self, count):
        if self._worker is not None and not self._worker.abort_requested:
            self._progress.setValue(count)

    @pyqtSlot()
    def _finished(self):
        worker, self._worker = self._worker, None
        if worker is None:
            return
        progress, self._progress = self._progress, None
        present, self._present_result = self._present_result, None
        progress.hide()
        progress.deleteLater()
        worker.deleteLater()
        if worker.abort_requested:
            return
        if worker.error:
            QMessageBox.warning(self._owner, progress.windowTitle(), worker.error)
            return
        present(worker.rows)

    def _show_result(self, rows, title, enqueue_paths):
        dialog = BatchPreflightDialog(
            rows, parent=self._owner, title=title, read_only=True, enqueue_paths=enqueue_paths,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def workers_for_shutdown(self):
        return (self._worker,) if self._worker is not None else ()

    @pyqtSlot()
    def shutdown(self):
        if self._worker is not None:
            self._worker.request_abort()
            self._progress.hide()
