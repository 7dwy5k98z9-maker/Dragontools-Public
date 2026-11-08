from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QApplication, QMainWindow, QMessageBox

from dragontools.core.windows_restart_policy import (
    ACTION_ALLOW, ACTION_BLOCK, DEFAULT_SNOOZE_MINUTES,
)
from dragontools.gui import windows_restart_view as module


@pytest.mark.parametrize("choice, expected", [
    ("Zulassen", ACTION_ALLOW),
    ("Nein, blockieren", ACTION_BLOCK),
    (f"In {DEFAULT_SNOOZE_MINUTES} Minuten erneut fragen", "snooze"),
    ("escape", ACTION_BLOCK),
])
def test_restart_dialog_choices_keep_blocking_as_the_default(qtbot, choice, expected):
    window = QMainWindow()
    qtbot.addWidget(window)
    view = module.WindowsRestartView(window, enable_status=True)

    def respond():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QMessageBox)
        buttons = {button.text(): button for button in dialog.buttons()}
        assert dialog.defaultButton() is buttons["Nein, blockieren"]
        if choice == "escape":
            qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        else:
            qtbot.mouseClick(buttons[choice], Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, respond)
    decision = SimpleNamespace(title="Neustart", message="Windows fragt einen Neustart an.")
    assert view.ask_user(decision) == expected


def test_released_guard_does_not_show_a_stale_block_notice(qtbot, monkeypatch):
    window = QMainWindow()
    qtbot.addWidget(window)
    view = module.WindowsRestartView(window, enable_status=True)
    pending = []
    monkeypatch.setattr(module.time, "monotonic", lambda: 100)
    monkeypatch.setattr(module.QTimer, "singleShot", lambda _delay, callback: pending.append(callback))
    view.show_block_notice(None)
    assert len(pending) == 1
    view.cancel_notices()
    pending.pop()()
    assert window.statusBar().currentMessage() == ""
