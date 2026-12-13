# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt6.QtWidgets import QMessageBox

from .conversion_queue_admission import worker_queue_is_running


class ConvertWidgetQueueManagementMixin:

    def add_dropped_files(self, paths: list[str], *, already_listed: bool = True) -> list[str] | None:
        if not self._guard_queue_edit_allowed("Dateien hinzufügen"):
            return None
        if already_listed:
            self._file_queue.on_files_dropped(paths)
            added = None
        else:
            added = self._file_queue.add_files(paths)
        self._refresh_queue_window()
        return added

    def _add_files(self):
        self._file_queue.add_files()
        self._refresh_queue_window()

    def _add_folder(self):
        self._file_queue.add_folder()
        self._refresh_queue_window()

    def _sync_queue_order(self):
        if not self._guard_queue_edit_allowed("Reihenfolge aendern"):
            return
        self._file_queue.sync_queue_order()
        self._refresh_queue_window()

    def _remove_path(self, path: str):
        if not self._guard_queue_edit_allowed("Dateien entfernen"):
            return
        self._file_queue.remove_path(path)
        self._refresh_queue_window()

    def _remove_paths(self, paths: list[str]):
        if paths and not self._guard_queue_edit_allowed("Dateien entfernen"):
            return
        self._file_queue.remove_paths(paths)
        self._refresh_queue_window()

    def remove_selected_files(self):
        if not self._guard_queue_edit_allowed("Dateien entfernen"):
            return
        self._file_queue.remove_selected()
        self._refresh_queue_window()

    def _confirm_clear_queue(self):
        if self._is_queue_blocking_move_active() or not self.file_list.count():
            return
        if (worker_queue_is_running(self._state.thread) or self._state.pending_postprocess_inputs
                or self._runtime_ui.is_move_active()):
            reply = QMessageBox.question(
                self,
                "Warteliste leeren?",
                "Sollen alle Einträge aus der Warteliste entfernt werden? "
                "Laufende Dateien werden zu Ende verarbeitet und anschließend wie geplant verschoben.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self._clear()

    def _clear(self):
        if self._is_queue_blocking_move_active():
            self._log("Warteschlange w\u00e4hrend Verschieben gesperrt: Warteschlange leeren.", "warn")
            return
        thread = getattr(self._state, "thread", None)
        try:
            conversion_running = bool(thread and thread.isRunning())
        except (AttributeError, RuntimeError, TypeError):
            conversion_running = False
        self._file_queue.clear()
        # Live conversion and post-processing still own their terminal results.
        if not (conversion_running or self._state.pending_postprocess_inputs or self._state.job_journal_current_paths):
            self._state.completed_inputs.clear()
            self._state.pending_remove_paths.clear()
        self._refresh_queue_window()
