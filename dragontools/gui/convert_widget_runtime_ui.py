# -*- coding: utf-8 -*-
"""Runtime UI state for the converter widget."""
from __future__ import annotations

from PyQt6.QtWidgets import QMessageBox


class ConvertWidgetRuntimeUI:
    """Own queue-lock and progress-widget state transitions."""

    def __init__(self, *, parent_widget, state, ui, log, refresh_queue) -> None:
        self.parent_widget = parent_widget
        self.state = state
        self.ui = ui
        self.log = log
        self.refresh_queue = refresh_queue

    def is_move_active(self) -> bool:
        worker = self.state.move_thread
        if worker is None:
            return False
        try:
            return bool(worker.isRunning())
        except (AttributeError, RuntimeError, TypeError):
            # QObject wrappers can survive their C++ QThread during teardown.
            return False

    def is_incremental_move_active(self) -> bool:
        return self.is_move_active() and bool(
            getattr(self.state, "incremental_move_active", False)
        )

    def is_queue_blocking_move_active(self) -> bool:
        return self.is_move_active() and not self.is_incremental_move_active()

    def set_start_controls_enabled(self, enabled: bool) -> None:
        self.ui.start_btn.setEnabled(enabled)
        self.ui.dv_remux_btn.setEnabled(enabled)
        self.ui.move_only_btn.setEnabled(enabled)

    def set_queue_edit_enabled(self, enabled: bool) -> None:
        allow_reorder_when_locked = (
            not enabled
            and self.state.thread is not None
            and not getattr(self.state, "waiting_for_scheduled_move", False)
            and not self.is_queue_blocking_move_active()
        )
        self.ui.file_list.set_edit_locked(
            not enabled,
            allow_reorder=allow_reorder_when_locked,
        )
        owner = self.parent_widget
        owner.add_files_btn.setEnabled(enabled)
        owner.add_folder_btn.setEnabled(enabled)
        owner.remove_btn.setEnabled(enabled)
        owner.clear_btn.setEnabled(enabled)
        reorder_enabled = bool(enabled or allow_reorder_when_locked)
        for name in ("queue_front_btn", "queue_up_btn", "queue_down_btn", "queue_back_btn"):
            button = getattr(owner, name, None)
            if button is not None:
                button.setEnabled(reorder_enabled)
        self.refresh_queue()

    def guard_queue_edit_allowed(self, action: str) -> bool:
        # The start reservation also spans terminal dialogs and queue cleanup.
        # That phase is not a pending start; a real move still blocks edits below.
        thread = getattr(self.state, "thread", None)
        waiting_for_move = getattr(self.state, "waiting_for_scheduled_move", False)
        starting = (
            bool(getattr(self.state, "start_reserved", False))
            and not bool(getattr(self.state, "finalization_in_progress", False))
            and (thread is None or waiting_for_move)
            and not self.is_move_active()
        )
        if not starting and not self.is_queue_blocking_move_active():
            return True
        self.log(f"Warteschlange während Verschieben gesperrt: {action}.", "warn")
        QMessageBox.information(
            self.parent_widget,
            "Warteschlange gesperrt",
            "Während der Startvorbereitung oder des Verschiebens sind Queue-Änderungen gesperrt.",
        )
        return False

    def reset_progress(self) -> None:
        self.state.last_total_pct = 0
        self.ui.file_bar.setValue(0)
        self.ui.file_bar.setFormat("%p%  –  aktuelle Datei")
        self.ui.progress_bar.setValue(0)
        self.ui.file_lbl.setText("")
        self.ui.eta_lbl.setText("")
        self.ui.total_lbl.setText("")
