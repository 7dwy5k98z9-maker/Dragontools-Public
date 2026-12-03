import pytest

from dragontools.core.mediainfo_probe_settings import (
    DEFAULT_MEDIAINFO_PROBES, SET_KEY_MEDIAINFO_PROBES, MediaInfoAttempt, MediaInfoProbeSettings,
    parse_mediainfo_speed, read_mediainfo_probe_settings,
)


@pytest.mark.parametrize(("entered", "expected"), [
    ("Standard", None), ("0", "0"), ("1.00", "1"), ("0,35", "0.35"), ("--ParseSpeed=0.1", "0.1"),
])
def test_parse_mediainfo_speed(entered, expected):
    assert parse_mediainfo_speed(entered) == expected


def test_dialog_saves_reordered_attempts_and_empty_list(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QMessageBox, QPushButton, QTableWidget, QComboBox
    from dragontools.gui import settings_dialog

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    assert read_mediainfo_probe_settings(settings) == DEFAULT_MEDIAINFO_PROBES
    settings.setValue(SET_KEY_MEDIAINFO_PROBES, "not json")
    assert read_mediainfo_probe_settings(settings) == DEFAULT_MEDIAINFO_PROBES
    monkeypatch.setattr(settings_dialog, "QSettings", lambda *args: settings)
    monkeypatch.setattr(settings_dialog, "log_qsettings_changes", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, message: pytest.fail(message))
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, _title, message: pytest.fail(message))
    dialog = settings_dialog.SettingsDialog(visible_sections=("media_analysis",))
    qtbot.addWidget(dialog)
    section = dialog._section_widgets["media_analysis"]
    table = section.findChild(QTableWidget)
    assert table.rowCount() == 3
    section.findChild(QComboBox).setCurrentIndex(1)
    table.item(2, 0).setText("0,35")
    table.item(2, 1).setText("4")
    table.setCurrentCell(2, 0)
    buttons = {button.text(): button for button in section.findChildren(QPushButton)}
    buttons["Nach oben"].click()
    buttons["Nach oben"].click()
    dialog._save()
    assert read_mediainfo_probe_settings(settings) == MediaInfoProbeSettings(
        (MediaInfoAttempt("0.35", 4), *DEFAULT_MEDIAINFO_PROBES.attempts[:2]), True,
    )
    for row in reversed(range(table.rowCount())):
        table.setCurrentCell(row, 0)
        buttons["Entfernen"].click()
    dialog._save()
    assert read_mediainfo_probe_settings(settings) == MediaInfoProbeSettings((), True)
