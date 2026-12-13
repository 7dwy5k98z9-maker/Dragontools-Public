# -*- coding: utf-8 -*-
"""Worker-Ende, Abbruch und Move-Entscheidung für Konvertierungsläufe."""
from __future__ import annotations

import traceback
from datetime import datetime

from .conversion_move_schedule import MoveTiming
from .conversion_scheduled_storage import change_scheduled_output


class ConversionResultFinishMixin:
    """Koordiniert das Ende des Workers bis zur Übergabe an Move/Finalizer."""

    def on_finished(self) -> None:
        try:
            ui = self._ui
            ui.pause_btn.setEnabled(False)
            ui.abort_btn.setEnabled(getattr(self._state, 'move_thread', None) is not None)
            ui.pause_btn.setText("⏸ Pause")
            if hasattr(ui.abort_btn, "setText"):
                ui.abort_btn.setText("❌ Abbrechen")
            if hasattr(ui.abort_btn, "setToolTip"):
                ui.abort_btn.setToolTip("Aktiven Vorgang abbrechen")
            ui.file_lbl.setText("")
            ui.eta_lbl.setText("")
            self._refresh_queue()

            if self._state.pending_postprocess_inputs:
                if not self._state.finish_waiting_for_postprocess:
                    self._log(
                        "✳️ Warte auf abgeschlossenes Post-Processing, bevor verschoben wird.",
                        "info",
                    )
                self._state.finish_waiting_for_postprocess = True
                return
            self._state.finish_waiting_for_postprocess = False

            finished_thread = self._state.thread
            schedule = getattr(self, "_move_schedule", None)
            aborted = bool(
                finished_thread and getattr(finished_thread, "abort_requested", False)
            )
            if schedule is not None and not schedule.conversion_finished:
                schedule.conversion_finished = True
                if not aborted:
                    change_scheduled_output(self._state, self._log, finished=True)
            if getattr(self._state, "move_thread", None) is not None:
                self._finish_waiting_for_move = True
                return
            self._finish_waiting_for_move = False
            if aborted:
                if schedule is not None:
                    self.end_move_schedule()
                self._handle_aborted_run(finished_thread)
                return

            ui.progress_bar.setValue(100)
            if schedule is None:
                move_files = sorted(self._state.fertig) if ui.move_cb.isChecked() else []
            elif getattr(self, "_file_move_plans", None):
                move_files, deadline = self.move_files_at_end()
                if self._state.move_thread is not None:
                    self._finish_waiting_for_move = True
                    return
                if deadline is not None:
                    self._wait_for_move_time(deadline)
                    return
                self.end_move_schedule()
            else:
                move_files = schedule.remaining(self._state.fertig) if schedule.timing is not None else []
                if move_files and schedule.timing == MoveTiming.AT_TIME and not schedule.due(datetime.now()):
                    self._wait_for_move_time(schedule.deadline)
                    return
                self.end_move_schedule()
            self._log("✅ Konvertierung abgeschlossen.")
            if move_files:
                move_result = self._start_move(move_files, finished_thread)
                # Legacy extensions returned None after a successful hand-off.
                # Only an explicit False means that no MoveThread owns the run.
                self._state.thread = None
                if move_result is False:
                    self._state.start_reserved = False
                self._refresh_queue()
            else:
                self._finalize_without_move(finished_thread)
        except Exception:
            details = traceback.format_exc()
            notifications = getattr(self, "_notifications", None)
            if notifications is not None:
                notifications.on_internal_error("Dragon Tools Abschlussfehler", details)
            self._log("❌ Unbehandelte Ausnahme in on_finished()", "error")
            self._log(details, "error")

    def _wait_for_move_time(self, deadline) -> None:
        message = f"Verschieben geplant für {deadline:%d.%m.%Y um %H:%M Uhr}"
        self._ui.file_lbl.setText(message)
        self._ui.abort_btn.setEnabled(True)
        if not self._state.waiting_for_scheduled_move:
            self._log(f"🕒 {message}", "info")
            self._state.waiting_for_scheduled_move = True
        self._set_queue_edit(False)

    def _finalize_without_move(self, finished_thread, *, keep_move_queue: bool = False) -> None:
        kwargs = {"keep_move_queue": True, "did_shutdown": True} if keep_move_queue else {}
        self.finalize_run(finished_thread, move_log=[], move_ok=0, move_errors=0, **kwargs)
        self._state.thread = None
        self._state.start_reserved = False
        self._ui.abort_btn.setEnabled(False)
        if keep_move_queue:
            self._ui.file_lbl.setText("")
        self._set_start_enabled(True)
        self._set_queue_edit(True)
        self._refresh_queue()

    def _handle_aborted_run(self, finished_thread) -> None:
        self._log("⏹ Konvertierung abgebrochen.")
        if self._should_offer_move_after_abort(finished_thread):
            move_files = list(self._state.fertig)
            if self._confirm_move_after_abort(len(move_files)):
                self._log(
                    f"📦 Abbruch: {len(move_files)} erfolgreich konvertierte Datei(en) "
                    "werden jetzt verschoben.",
                    "warn",
                )
                move_result = self._start_move(move_files, finished_thread)
                self._state.thread = None
                if move_result is False:
                    self._state.start_reserved = False
                self._refresh_queue()
                return
            self._log(
                "ℹ️ Abbruch: Erfolgreich konvertierte Datei(en) werden nicht verschoben.",
                "info",
            )
            change_scheduled_output(self._state, self._log, cancel=True)
            self.finalize_run(
                finished_thread,
                move_log=[],
                did_shutdown=True,
                move_ok=0,
                move_errors=0,
            )
        else:
            change_scheduled_output(self._state, self._log, cancel=True)
            self._finish_job_journal(finished_thread, status="aborted")
            self._clear()

        self._state.thread = None
        self._state.start_reserved = False
        self._set_start_enabled(True)
        self._set_queue_edit(True)
        self._refresh_queue()

    def _should_offer_move_after_abort(self, finished_thread) -> bool:
        if not finished_thread or not getattr(finished_thread, "abort_requested", False):
            return False
        return bool(self._state.fertig)

    def _confirm_move_after_abort(self, count: int) -> bool:
        try:
            from PyQt6.QtWidgets import QMessageBox

            box = QMessageBox(self._parent_widget)
            box.setWindowTitle("Abbruch - Dateien verschieben?")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(
                f"{count} erfolgreich konvertierte Datei(en) wurden noch nicht verschoben."
            )
            box.setInformativeText(
                "Sollen diese Dateien jetzt noch automatisch verschoben werden?"
            )
            yes_btn = box.addButton("Ja, verschieben", QMessageBox.ButtonRole.YesRole)
            box.addButton("Nein", QMessageBox.ButtonRole.NoRole)
            box.setDefaultButton(yes_btn)
            box.exec()
            return box.clickedButton() is yes_btn
        except Exception as exc:
            self._log(
                f"Abbruch-Verschiebeabfrage konnte nicht angezeigt werden: {exc}",
                "warn",
            )
            return False
