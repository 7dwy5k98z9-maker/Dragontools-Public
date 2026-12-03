import os

import pytest

from dragontools.core.general_rename import apply_general_rename, preview_general_rename


def _file(directory, name, content=b"example bytes"):
    path = directory / name
    path.write_bytes(content)
    return path


def _preview(paths, search, replacement, *, regex=False, case_sensitive=False):
    from dragontools.gui.general_rename_pattern import compile_filename_substitution

    substitute = compile_filename_substitution(search, replacement, regex=regex, case_sensitive=case_sensitive)
    return preview_general_rename(paths, substitute, should_stop=lambda: False)


def test_preview_and_rename_across_file_types_without_changing_content(tmp_path, monkeypatch):
    from dragontools.core import transaction_identity

    monkeypatch.setattr(transaction_identity, "_content_digest", lambda *_: pytest.fail("Unexpected SHA read"))
    paths = [_file(tmp_path, f"bsf-S01E02-fasjkh{extension}") for extension in (".mkv", ".FLAC", ".pdf", "")]
    unmatched = _file(tmp_path, "other.mp3")
    rows = _preview([*paths, unmatched], "BSF-S01E02-FASJKH", "Black Sword - S01E01")
    assert [row.status for row in rows] == ["ready"] * 4 + ["unmatched"]
    assert all(path.is_file() for path in paths)
    for path, row in zip(paths, rows):
        renamed = apply_general_rename(row)
        assert renamed.status == "done"
        assert renamed.source == tmp_path / ("Black Sword - S01E01" + path.suffix)
        assert renamed.source.read_bytes() == b"example bytes"
        assert not path.exists()
    assert unmatched.is_file()


def test_regex_preserves_capture_values_and_unicode_offsets(tmp_path):
    pytest.importorskip("PyQt6.QtCore")
    paths = [_file(tmp_path, "🎵bsf-S01E02-alt🎵.flac"), _file(tmp_path, "bsf-S01E03-new.mkv")]
    rows = _preview(paths, r"bsf-(?P<folge>S\d{2}E\d{2})-[a-z]+", r"Black Sword - \g<folge>", regex=True)
    assert [row.target.name for row in rows] == ["🎵Black Sword - S01E02🎵.flac", "Black Sword - S01E03.mkv"]
    assert _preview(paths[1:], r"(bsf)-(S\d+E\d+)-.*", r"\2 - \1", regex=True)[0].target.name == "S01E03 - bsf.mkv"
    with pytest.raises(ValueError, match="nicht vorhanden"):
        _preview(paths, r"(bsf)", r"\g<folge>", regex=True)
    with pytest.raises(ValueError, match="Ungültiges Suchmuster"):
        _preview(paths, "(", "x", regex=True)


def test_regex_budget_rejects_excessive_backtracking(tmp_path):
    pytest.importorskip("PyQt6.QtCore")
    path = _file(tmp_path, "a" * 220 + "bbx.txt")
    row, = _preview([path], r"(a+)+b$", "name", regex=True)
    assert row.status == "invalid" and "Limit" in row.detail


def test_preview_rejects_duplicate_occupied_and_invalid_targets(tmp_path):
    first = _file(tmp_path, "one.txt")
    second = _file(tmp_path, "two.txt")
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    third = _file(other_dir, "three.txt")
    rows = preview_general_rename(
        [first, second, third], lambda _stem: ("target", 1), should_stop=lambda: False,
    )
    assert [row.status for row in rows] == ["conflict", "conflict", "ready"]
    existing = _file(tmp_path, "target.txt", b"original destination")
    row, = _preview([first], "one", "target")
    assert row.status == "conflict"
    assert apply_general_rename(row) == row
    assert existing.read_bytes() == b"original destination"
    for name in ("", "../outside", "CON", "file:stream", "name*invalid"):
        assert _preview([first], "one", name)[0].status == "invalid"


def test_commit_fails_safely_on_new_target_or_changed_source(tmp_path):
    source = _file(tmp_path, "song.mp3")
    row, = _preview([source], "song", "track")
    existing = _file(tmp_path, "track.mp3", b"arrived after preview")
    assert apply_general_rename(row).status == "failed"
    assert existing.read_bytes() == b"arrived after preview" and source.is_file()
    existing.unlink()
    source.write_bytes(b"new contents of a different length")
    result = apply_general_rename(row)
    assert result.status == "failed" and "verändert" in result.detail
    assert source.read_bytes() == b"new contents of a different length"
    assert not existing.exists()


def test_case_only_rename(tmp_path):
    source = _file(tmp_path, "song.FLAC")
    row, = _preview([source], "song", "Song", case_sensitive=True)
    assert row.status == "ready"
    target = apply_general_rename(row)
    assert target.status == "done"
    assert os.listdir(tmp_path) == ["Song.FLAC"]


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length paths")
def test_rename_keeps_long_windows_path_usable(tmp_path):
    from pathlib import Path
    from dragontools.core.path_syntax import to_long_path

    folder = tmp_path / ("serie_" * 16) / ("staffel_" * 20)
    long_folder = Path(to_long_path(folder))
    long_folder.mkdir(parents=True)
    _file(long_folder, "original.flac")
    row, = _preview([folder / "original.flac"], "original", "neu")
    result = apply_general_rename(row)
    assert result.status == "done" and result.source == folder / "neu.flac"
    assert (long_folder / "neu.flac").read_bytes() == b"example bytes"


def test_cancel_after_one_file_keeps_remaining_sources(tmp_path):
    pytest.importorskip("PyQt6.QtCore")
    from dragontools.gui.general_rename_widget import _apply_rows

    first = _file(tmp_path, "demo.ogg")
    second = _file(tmp_path, "demo.txt")
    rows = _preview([first, second], "demo", "target")
    stop = iter([False, True])
    result = _apply_rows(rows, lambda: next(stop), lambda _position: None)
    assert [row.status for row in result] == ["done", "pending"]
    assert (tmp_path / "target.ogg").exists()
    assert second.exists() and not (tmp_path / "target.txt").exists()


def test_named_regex_preset_survives_reopen_in_rename_tab(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QInputDialog

    from dragontools.core.general_rename_presets import RenamePresetStore
    from dragontools.gui.general_rename_widget import GeneralRenameWidget

    store = RenamePresetStore(tmp_path / "general_rename_profiles.json")
    widget = GeneralRenameWidget(preset_store=store)
    qtbot.addWidget(widget)
    widget.search.setText(r"bsf-(S\d{2}E\d{2})-.*")
    widget.replacement.setText(r"Black Sword - \1")
    widget.regex.setChecked(True)
    widget.case_sensitive.setChecked(True)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_kw: ("Black Sword", True))
    widget.preset_save_button.click()

    reopened = GeneralRenameWidget(preset_store=RenamePresetStore(store.path))
    qtbot.addWidget(reopened)
    index = reopened.preset_combo.findText("Black Sword")
    assert index > 0
    reopened.preset_combo.setCurrentIndex(index)
    reopened.preset_combo.activated.emit(index)
    assert reopened.search.text() == widget.search.text()
    assert reopened.replacement.text() == widget.replacement.text()
    assert reopened.regex.isChecked() and reopened.case_sensitive.isChecked()


def test_rename_presets_use_settings_backup_and_detect_concurrent_updates(tmp_path):
    from dragontools.core.general_rename_presets import RenamePreset, RenamePresetStore
    from dragontools.core.settings_backup import export_backup, restore_backup
    from dragontools.tests.test_settings_backup import FakeSettings

    source, restored = tmp_path / "source", tmp_path / "restored"
    store = RenamePresetStore(source / "general_rename_profiles.json")
    template = RenamePreset("Audio", "Demo", "Aufnahme", False, False)
    changed = RenamePreset("Audio", "Demo", "Mix", False, True)
    store.save(template)
    store.save(changed, previous=template)
    with pytest.raises(ValueError, match="inzwischen geändert"):
        store.save(template, previous=template)

    archive = tmp_path / "backup.zip"
    export_backup(archive, settings=FakeSettings(), documents_dir=source)
    restore_backup(archive, settings=FakeSettings(), documents_dir=restored)
    assert RenamePresetStore(restored / store.path.name).load() == {"audio": changed}


def test_undo_history_tracks_only_completed_files_and_keeps_conflicts(tmp_path, monkeypatch):
    from dragontools.core import transaction_identity
    from dragontools.core.general_rename import preview_undo_rename
    from dragontools.core.general_rename_history import RenameHistory
    from dragontools.gui.general_rename_widget import _apply_rows

    monkeypatch.setattr(transaction_identity, "_content_digest", lambda *_: pytest.fail("Unexpected SHA read"))
    sources = [_file(tmp_path, f"before.{extension}") for extension in ("flac", "mkv", "txt")]
    rows = _preview(sources, "before", "after")
    stop = iter([False, False, True])
    results = _apply_rows(rows, lambda: next(stop), lambda _: None, capture_undo=True)
    history = RenameHistory(tmp_path / "rename_history.json")
    history.append(result.undo_entry for result in results if result.undo_entry)
    batch, = RenameHistory(history.path).load().values()
    assert [entry.original for entry in batch.entries] == sources[:2]
    assert sources[2].exists()

    _file(tmp_path, "before.flac", b"unrelated file")
    (tmp_path / "after.mkv").write_bytes(b"edited")
    preview = preview_undo_rename(batch.entries, should_stop=lambda: False)
    assert [row.status for row in preview] == ["conflict", "invalid"]
    assert sources[0].read_bytes() == b"unrelated file"
    assert not sources[1].exists()
    sources[0].unlink()
    preview = preview_undo_rename(batch.entries, should_stop=lambda: False)
    results = _apply_rows(preview, lambda: False, lambda _: None)
    history.record_undo(batch, [row.source for row in results if row.status == "done"])
    assert sources[0].read_bytes() == b"example bytes"
    assert (tmp_path / "after.mkv").read_bytes() == b"edited"
    remaining, = history.load().values()
    assert [entry.original for entry in remaining.entries] == [sources[1]]


def test_general_rename_tab_previews_then_executes_undo(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog, QInputDialog

    from dragontools.core.general_rename_history import RenameHistory
    from dragontools.core.general_rename_presets import RenamePresetStore
    from dragontools.gui import general_rename_widget

    source = _file(tmp_path, "before.flac")
    row, = _preview([source], "before", "after")
    renamed = apply_general_rename(row, capture_undo=True)
    history = RenameHistory(tmp_path / "history.json")
    history.append([renamed.undo_entry])
    widget = general_rename_widget.GeneralRenameWidget(
        preset_store=RenamePresetStore(tmp_path / "presets.json"), history=history,
    )
    qtbot.addWidget(widget)
    widget.add_files([str(renamed.source)])

    def choose(_parent, _title, _caption, entries, **_kwargs):
        return entries[0], True

    def accept(dialog):
        assert dialog.windowTitle() == "Vorschau der Rücknahme"
        assert renamed.source.is_file() and not source.exists()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QInputDialog, "getItem", choose)
    monkeypatch.setattr(general_rename_widget, "exec_owned_dialog", accept)
    widget.undo_button.click()
    qtbot.waitUntil(lambda: source.exists() and widget._thread is None, timeout=5000)
    assert not history.load()
    assert [item.source for item in widget.model.rows] == [source]
    assert "1 zurückbenannt" in widget.status.text()


def test_main_window_rename_tab_previews_before_applying(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings, Qt
    from PyQt6.QtWidgets import QFileDialog, QMainWindow, QMessageBox, QWidget

    from dragontools.gui import main_window_tabs
    from dragontools.core import general_rename_history
    from dragontools.gui.general_rename_widget import GeneralRenameWidget
    from dragontools.gui.tab_lazy_loading import find_tab_index
    from dragontools.gui.tab_manager import TabManagerDialog

    visible = {key: key in {"h265", "general_rename"} for key, _label in TabManagerDialog.TABS}
    monkeypatch.setattr(main_window_tabs, "get_visible_tabs", lambda: visible)
    monkeypatch.setattr(general_rename_history, "app_documents_dir", lambda: tmp_path)

    class TestWindow(main_window_tabs.MainWindowTabsMixin, QMainWindow):
        def _create_tab_widget(self, key):
            return QWidget() if key == "h265" else super()._create_tab_widget(key)

    window = TestWindow()
    qtbot.addWidget(window)
    window._settings = QSettings(str(tmp_path / "tabs.ini"), QSettings.Format.IniFormat)
    window._tab_widgets = {}
    window._init_tabs()
    assert window._tab_widgets["general_rename"] is None
    index = find_tab_index(window, "general_rename")
    assert window.tabs.tabText(index) == "Dateien umbenennen"
    window.tabs.setCurrentIndex(index)
    widget = window.tabs.currentWidget()
    assert isinstance(widget, GeneralRenameWidget)
    window.show()
    sources = [_file(tmp_path, "demo.ogg"), _file(tmp_path, "demo.txt")]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: ([str(path) for path in sources], ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    qtbot.mouseClick(widget._add, Qt.MouseButton.LeftButton)
    widget.add_files([sources[0]])
    assert widget.model.rowCount() == 2
    widget.search.setText("demo")
    widget.replacement.setText("preview")
    qtbot.mouseClick(widget.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(widget.apply_button.isEnabled)
    assert all(path.is_file() for path in sources)
    widget.replacement.setText("result")
    assert not widget.apply_button.isEnabled()
    qtbot.mouseClick(widget.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(widget.apply_button.isEnabled)
    qtbot.mouseClick(widget.apply_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "2 umbenannt" in widget.status.text())
    assert not widget.apply_button.isEnabled()
    assert [row.source.name for row in widget.model.rows] == ["result.ogg", "result.txt"]
