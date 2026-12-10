from threading import Event

from PyQt6.QtWidgets import QDialog

from dragontools.gui import preflight_dialog as module


def test_preflight_waits_for_folder_search_and_explicit_choice(qtbot, tmp_path, monkeypatch):
    tv = tmp_path / "TV"
    first = str(tmp_path / "Alpha.S01E01.mkv")
    second = str(tmp_path / "Beta.S01E01.mkv")
    existing = str(tv / "Alpha (2020)")
    choices = [str(tv / f"Beta ({year})") for year in (2003, 2024)]
    finish = Event()

    def lookup(_dialog, jobs, results, _online):
        (_, key_a, _), (_, key_b, _) = jobs
        results.put(("series", key_a, dict(
            __existing_series_dir__=existing, base=str(tv), series_name="Alpha",
        )))
        if finish.wait(5):
            results.put(("series", key_b, dict(
                __series_dir_choices__=[{"base": str(tv), "path": path} for path in choices],
                series_name="Beta",
            )))
        results.put(("done", "", None))

    monkeypatch.setattr(module.PreFlightDialog, "_online_metadata_enabled", lambda _dialog: False)
    monkeypatch.setattr(module, "media_library_preflight_enabled", lambda: False)
    monkeypatch.setattr(module.PreFlightDialog, "_run_online_metadata_lookup", lookup)
    dialog = module.PreFlightDialog([first, second], str(tv), None, None)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog._start_button.isEnabled()
    try:
        qtbot.waitUntil(lambda: dialog._metadata_started and dialog._metadata_request_guard.pending_count == 1)
        assert not dialog._start_button.isEnabled()
        dialog.accept()
        assert dialog.result() != QDialog.DialogCode.Accepted
    finally:
        finish.set()

    folder_choices = dialog._widgets[1]._folder_choice_combo
    qtbot.waitUntil(folder_choices.isVisible)
    assert not dialog._start_button.isEnabled()
    folder_choices.setCurrentIndex(2)
    assert dialog._start_button.isEnabled()
    dialog._start_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    targets = dialog.get_planned_targets()
    assert "Alpha (2020)" in targets[first]
    assert "Beta (2024)" in targets[second]
