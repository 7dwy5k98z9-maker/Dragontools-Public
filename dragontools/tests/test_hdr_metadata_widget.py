from pathlib import Path
from types import SimpleNamespace

import pytest

from dragontools.gui import hdr_metadata_widget
from dragontools.gui.main_window_tabs import MainWindowTabsMixin
from dragontools.gui.tab_manager import TabManagerDialog


def test_hdr_metadata_tab_uses_selected_job_options(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(hdr_metadata_widget, "app_qsettings", lambda: None)
    widget = MainWindowTabsMixin._create_tab_widget(None, "hdr_metadata")
    qtbot.addWidget(widget)
    assert ("hdr_metadata", "Bildmetadaten") in TabManagerDialog.TABS
    a = tmp_path / "Film.mkv"
    a.write_bytes(b"fixture")
    widget._add_paths([str(a), str(a)])
    assert widget.files.count() == 1
    assert widget.output.currentData() is False
    assert widget.profile.currentData() == "A"
    assert not widget.target.isEnabled()
    widget.mode.setCurrentIndex(1)
    assert widget.mode.currentData() == (False, True)
    assert not widget.profile.isEnabled()
    widget.mode.setCurrentIndex(2)
    widget.profile.setCurrentIndex(1)
    assert widget.target.isEnabled()
    widget.target.setValue(600)

    captured = []
    monkeypatch.setattr(hdr_metadata_widget, "start_utility_worker", lambda _owner, worker: captured.append(worker))
    widget._start()
    (worker,) = captured
    assert tuple(map(Path, worker.files)) == (a,)
    assert worker.hdr10plus and worker.dv81 and not worker.replace_original
    assert worker.encoder_options["hdr10plus_profile"] == "B"
    assert worker.encoder_options["hdr10plus_target_nits"] == 600
    assert widget.iter_shutdown_workers() == (worker,)


@pytest.mark.parametrize("timing", ["each", "all", "at_time"])
def test_metadata_moves_use_the_durable_queue(qapp, tmp_path, monkeypatch, timing):
    from dragontools.core import scheduled_moves
    from dragontools.core.logger import DragonLogger
    from dragontools.worker import hdr_metadata_thread as module

    monkeypatch.setattr(scheduled_moves, "app_documents_dir", lambda root=None: tmp_path)
    monkeypatch.setattr(module, "create_worker_logger", lambda **kwargs: DragonLogger(
        tmp_path, log_enabled=False, gui_callback=kwargs["gui_callback"],
    ))
    successful = tmp_path / "success.mkv"
    skipped = tmp_path / "skipped.mkv"
    successful.write_bytes(b"remuxed video")
    destination = tmp_path / "library"
    destination.mkdir()
    run = dict(run_id="hdr_test", codec="h265", pid=0, timing=timing, conversion_finished=False,
               deadline="2040-01-01T04:30:00" if timing == "at_time" else None,
               target_paths=dict.fromkeys(("tv", "anime", "film"), str(destination)),
               episode_replacement_mode="off", conflict_mode="skip")
    worker = module.HDRMetadataThread(
        [successful, skipped], tools=SimpleNamespace(hdr10plus_tool="", dovi_tool=""),
        hdr10plus=True, dv81=True, encoder_options={}, replace_original=True,
        move_run=run, move_target=str(destination),
    )
    monkeypatch.setattr(worker.service, "remux", lambda source, *_a, **_kw: SimpleNamespace(
        output=source if source == successful else None, duration_s=3600,
    ))
    enqueued, logs = [], []
    worker.move_scheduled.connect(enqueued.append)
    worker.log_line.connect(logs.append)
    worker.run()
    saved, = scheduled_moves.scheduled_move_runs()
    assert len(enqueued) == 1 and enqueued[0]["run_id"] == saved["run_id"]
    assert saved["timing"] == timing and saved["deadline"] == run["deadline"]
    assert saved["conversion_finished"]
    ready, blocked = scheduled_moves.prepare_scheduled_resume(saved)
    assert not blocked and list(ready) == [str(successful)]
    assert any("Videolaufzeit" in line for line in logs)
    assert any("Gesamtdauer" in line for line in logs)
