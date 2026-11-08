"""Qt controls and feedback for the Windows restart guard."""
from __future__ import annotations

import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QLabel, QMessageBox

from ..core.windows_restart_policy import ACTION_ALLOW, ACTION_BLOCK, DEFAULT_SNOOZE_MINUTES


class WindowsRestartView:
    """Own status rendering, restart dialogs and queued status-bar notices."""

    def __init__(self, window, *, enable_status: bool):
        self._window = window
        self._last_notice_at = 0.0
        self._notice_generation = 0
        self.label = None
        status_bar = getattr(window, "statusBar", None)
        if enable_status and callable(status_bar):
            self.label = QLabel("Neustartschutz: bereit", window)
            status_bar().addPermanentWidget(self.label)

    def shutdown_after_enabled(self) -> bool:
        widgets = getattr(self._window, "_tab_widgets", {}) or {}
        values = widgets.values() if hasattr(widgets, "values") else widgets
        for widget in values:
            for owner in (widget, getattr(widget, "w", None), getattr(widget, "ui", None)):
                checkbox = getattr(owner, "shut_cb", None)
                if checkbox is None:
                    continue
                try:
                    if bool(checkbox.isChecked()):
                        return True
                except Exception:
                    continue
        return False

    def set_status(self, state: str, detail: str, *, power_error, log_error, log_path):
        if power_error:
            state = "eingeschränkt"
            detail += "\nZusätzlicher Schutz nicht bestätigt: " + power_error
        if log_error:
            state += " (Protokollfehler)"
            detail += "\nProtokoll nicht verfügbar: " + str(log_error)
        if self.label is not None:
            self.label.setText("Neustartschutz: " + state)
            self.label.setToolTip(detail + "\nProtokoll: " + str(log_path))
            color = "#26703b" if state == "aktiv" else ("#a65a00" if "eingeschränkt" in state or log_error else "")
            self.label.setStyleSheet(f"color: {color};" if color else "")
        return state, detail

    def ask_user(self, decision) -> str:
        box = QMessageBox(self._window)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(decision.title)
        box.setText(decision.message)
        box.setInformativeText("Möchtest du den Neustart zulassen?")
        allow = box.addButton("Zulassen", QMessageBox.ButtonRole.AcceptRole)
        block = box.addButton("Nein, blockieren", QMessageBox.ButtonRole.RejectRole)
        snooze = box.addButton(
            f"In {DEFAULT_SNOOZE_MINUTES} Minuten erneut fragen",
            QMessageBox.ButtonRole.ActionRole,
        )
        box.setDefaultButton(block)
        box.exec()
        clicked = box.clickedButton()
        if clicked is allow:
            return ACTION_ALLOW
        if clicked is snooze:
            return "snooze"
        return ACTION_BLOCK

    def show_block_notice(self, decision) -> None:
        now = time.monotonic()
        if now - self._last_notice_at < 30:
            return
        self._last_notice_at = now
        generation = self._notice_generation

        def show() -> None:
            if generation != self._notice_generation:
                return
            status_bar = getattr(self._window, "statusBar", None)
            if callable(status_bar):
                status_bar().showMessage("Windows-Neustartanforderung abgelehnt: DragonTools arbeitet noch.", 15000)

        QTimer.singleShot(0, show)

    def cancel_notices(self) -> None:
        self._notice_generation += 1
