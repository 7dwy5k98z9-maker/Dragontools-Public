"""Resume durable move schedules using the converter's existing move lifecycle."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from time import monotonic

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

from ..core.scheduled_moves import (
    claim_scheduled_run, prepare_scheduled_resume, release_scheduled_run,
    resume_move_context, scheduled_due, scheduled_move_runs,
)
from .tab_lazy_loading import cached_tab_widget


_RETRY_DELAY_S = 15


def scheduled_move_recovery_for(window, ensure_converter):
    controller = getattr(window, "_scheduled_move_controller", None)
    if controller is None:
        def find_converter(codec):
            return cached_tab_widget(window, codec) or ensure_converter(codec)

        controller = window._scheduled_move_controller = ScheduledMoveRecovery(window, find_converter)
    return controller


class ScheduledMoveCheck(QThread):
    checked = pyqtSignal(object)

    def __init__(self, run_id, parent):
        super().__init__(parent)
        self.run_id = run_id

    def run(self):
        claimed = False
        try:
            run = claim_scheduled_run(self.run_id, raise_if_busy=True)
            if run is None:
                self.checked.emit({"missing": True})
                return
            claimed = True
            ready, blocked = prepare_scheduled_resume(run)
            context = resume_move_context(run, ready) if ready else {}
            if self.isInterruptionRequested():
                release_scheduled_run(self.run_id)
                return
            self.checked.emit({"files": list(ready), "context": context, "blocked": blocked, "run": run})
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            if claimed:
                try:
                    release_scheduled_run(self.run_id)
                except (OSError, ValueError):
                    pass
            self.checked.emit({"error": str(exc) or type(exc).__name__, "retry": isinstance(exc, OSError)})


class ScheduledMoveRecovery(QObject):
    def __init__(self, window, find_converter):
        super().__init__(window)
        self.window = window
        self._find_converter = find_converter
        self._armed = {}
        self._retry_at = {}
        self._check = None
        self._suspended = False
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._tick)

    def startup(self):
        runs = scheduled_move_runs()
        if not runs:
            return
        now = datetime.now()
        due = sum(scheduled_due(run, now) for run in runs)
        self._message(f"{len(runs)} gespeicherte Verschiebepläne gefunden, davon {due} fällig.")
        for run in runs:
            # An interrupted all-files conversion still needs an explicit
            # decision about moving the already completed subset.
            if run.get("timing") != "all" or run.get("conversion_finished"):
                self._arm(run)

    def suspend(self):
        self._suspended = True
        self._timer.stop()

    def resume(self):
        self._suspended = False
        if self._armed:
            self._timer.start()

    def enqueue(self, run):
        """Arm a durable plan created by another tab in the current session."""
        self._arm(run)

    def show(self):
        runs = scheduled_move_runs()
        if not runs:
            QMessageBox.information(self.window, "Geplante Verschiebeaufträge", "Es sind keine Pläne gespeichert.")
            return
        choices = {self._label(run): run for run in runs}
        selected, ok = QInputDialog.getItem(
            self.window, "Geplante Verschiebeaufträge", "Plan zum Wiederaufnehmen auswählen",
            list(choices), editable=False,
        )
        if ok and selected in choices:
            self._arm(choices[selected])
            self._tick()

    def _label(self, run):
        deadline = run.get("deadline")
        status = "Fällig" if scheduled_due(run, datetime.now()) else "Geplant"
        if run.get("timing") == "all" and not run.get("conversion_finished"):
            status = "Konvertierung unterbrochen"
        if deadline:
            status += f" · {datetime.fromisoformat(deadline):%d.%m.%Y %H:%M}"
        first = next(iter(run["files"].values()))
        return f'{status} · {len(run["files"])} Datei(en) · {Path(first["source"]).name} · {run["run_id"]}'

    def _arm(self, run):
        run_id = run["run_id"]
        self._armed[run_id] = run
        self._retry_at.pop(run_id, None)
        if not self._timer.isActive():
            self._timer.start()

    def _disarm(self, run_id):
        self._armed.pop(run_id, None)
        self._retry_at.pop(run_id, None)

    def _retry_later(self, run_id, reason):
        self._retry_at[run_id] = monotonic() + _RETRY_DELAY_S
        self._message(f"{reason} Neuer Versuch frühestens in {_RETRY_DELAY_S} Sekunden.")

    def _converter(self, run):
        return self._find_converter(run.get("codec", "h265"))

    @staticmethod
    def _busy(widget):
        return widget is None or not widget.can_resume_scheduled_move()

    def _tick(self):
        if self._suspended or self._check is not None or not self._armed or QApplication.activeModalWidget():
            return
        now = datetime.now()
        retry_clock = monotonic()
        for run_id, run in self._armed.items():
            if run_id in self._retry_at and retry_clock < self._retry_at[run_id]:
                continue
            if not scheduled_due(run, now) or self._busy(self._converter(run)):
                continue
            self._check = ScheduledMoveCheck(run_id, self)
            self._check.checked.connect(self._start_checked)
            self._check.finished.connect(self._check_finished)
            self._check.start()
            break

    def _start_checked(self, result):
        run_id = self._check.run_id
        if result.get("missing"):
            self._disarm(run_id)
            return
        if error := result.get("error"):
            if result.get("retry"):
                self._retry_later(run_id, error)
            else:
                self._disarm(run_id)
                self._message(error)
            return
        run, files, blocked = result["run"], result["files"], result["blocked"]
        if self._suspended or QApplication.activeModalWidget():
            self._release(run_id)
            return
        widget = self._converter(run)
        if self._busy(widget):
            self._release(run_id)
            return
        if files and not widget.start_scheduled_move(files, result["context"]):
            self._retry_later(run_id, "Verschiebeauftrag konnte nicht gestartet werden.")
            self._release(run_id)
            return
        if not files:
            self._release(run_id)
        self._disarm(run_id)
        if blocked:
            first, reason = next(iter(blocked.items()))
            self._message(f"{len(blocked)} Datei(en) warten auf Prüfung. {Path(first).name} – {reason}")
        elif files:
            self._message(f"{len(files)} Datei(en) aus dem Verschiebeplan werden verschoben.")

    def _release(self, run_id):
        try:
            release_scheduled_run(run_id)
        except (OSError, ValueError) as exc:
            self._message(str(exc))

    def _check_finished(self):
        check, self._check = self._check, None
        if check is not None:
            check.deleteLater()
        if not self._armed:
            self._timer.stop()

    def iter_shutdown_workers(self):
        return (self._check,) if self._check is not None else ()

    def _message(self, text):
        self.window.statusBar().showMessage(text, 12000)
