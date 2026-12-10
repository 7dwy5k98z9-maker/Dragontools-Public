"""Cancellable shutdown countdown shared by conversion and move completion."""
from math import ceil
from time import monotonic

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from ..core.settings_access import app_qsettings, settings_int
from ..core.settings_storage import SET_KEY_SHUTDOWN_COUNTDOWN
from .ui_helpers import install_persistent_window_geometry


def confirm_shutdown_countdown(parent) -> bool:
    seconds = settings_int(
        app_qsettings(), SET_KEY_SHUTDOWN_COUNTDOWN, 30, minimum=5, maximum=300,
    )
    dialog = QDialog(parent)
    dialog.setWindowTitle("Herunterfahren")
    dialog.setMinimumWidth(360)
    install_persistent_window_geometry(dialog, "shutdown_countdown_dialog")

    layout = QVBoxLayout(dialog)
    label = QLabel()
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setStyleSheet("font-size:14px; padding:12px;")
    layout.addWidget(label)

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    buttons.addButton("Jetzt herunterfahren", QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    cancel.setText("Abbrechen")
    cancel.setDefault(True)
    layout.addWidget(buttons)

    deadline = monotonic() + seconds

    def update_countdown():
        remaining = ceil(deadline - monotonic())
        if remaining <= 0:
            dialog.accept()
            return
        label.setText(
            "PC herunterfahren?<br><br>"
            f"<b style='font-size:22px;'>{remaining}</b>"
            "<br>Sekunden bis zum automatischen Herunterfahren"
        )

    timer = QTimer(dialog)
    timer.setInterval(250)
    timer.timeout.connect(update_countdown)
    update_countdown()
    timer.start()
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        timer.stop()
        dialog.deleteLater()
