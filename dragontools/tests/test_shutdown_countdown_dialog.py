from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QWidget

from dragontools.gui import convert_widget_host_actions, shutdown_countdown_dialog
from dragontools.gui import watch_folder_main_window_bridge


@pytest.mark.parametrize("decision", ["timeout", "cancel", "now"])
def test_conversion_shutdown_countdown_schedules_only_when_accepted(qapp, qtbot, monkeypatch, decision):
    owner = QWidget()
    qtbot.addWidget(owner)
    state = SimpleNamespace(watch_intake_blocked=False)
    host = convert_widget_host_actions.ConvertWidgetHostActions(parent_widget=owner, state=state)
    schedule = Mock()
    stop_watch_folder = Mock()
    monkeypatch.setattr(convert_widget_host_actions, "schedule_system_shutdown", schedule)
    monkeypatch.setattr(watch_folder_main_window_bridge, "stop_watch_folder_controller", stop_watch_folder)
    monkeypatch.setattr(shutdown_countdown_dialog, "app_qsettings", lambda: SimpleNamespace(value=lambda *_: 5))
    monkeypatch.setattr(shutdown_countdown_dialog, "install_persistent_window_geometry", lambda *_: None)
    displayed = []

    def interact():
        dialog = qapp.activeModalWidget()
        if not isinstance(dialog, QDialog):
            return
        displayed.append([label.text() for label in dialog.findChildren(QLabel)])
        buttons = dialog.findChild(QDialogButtonBox)
        if decision == "cancel":
            buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        elif decision == "now":
            next(button for button in buttons.buttons()
                 if buttons.buttonRole(button) == QDialogButtonBox.ButtonRole.AcceptRole).click()

    def dismiss_stuck_dialog():
        dialog = qapp.activeModalWidget()
        if dialog is not None:
            dialog.reject()

    observer = QTimer(owner)
    observer.setSingleShot(True)
    observer.timeout.connect(interact)
    observer.start(30)
    watchdog = QTimer(owner)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(dismiss_stuck_dialog)
    watchdog.start(8000)
    try:
        host.confirm_shutdown()
    finally:
        watchdog.stop()
        observer.stop()

    assert state.watch_intake_blocked
    stop_watch_folder.assert_called_once_with(owner)
    assert displayed and any(">5</b>" in text for text in displayed[0])
    if decision == "cancel":
        schedule.assert_not_called()
    else:
        schedule.assert_called_once_with(delay_seconds=5, log=host.log)
