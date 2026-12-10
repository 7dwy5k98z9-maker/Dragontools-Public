from pathlib import Path
from types import SimpleNamespace

import pytest

from dragontools.gui import hdr_metadata_widget
from dragontools.gui.main_window_tabs import MainWindowTabsMixin
from dragontools.gui.tab_manager import TabManagerDialog


def test_hdr_metadata_tab_uses_selected_job_options(qtbot, tmp_path, monkeypatch):
    from dragontools.worker.worker_events import FilePhaseProgress, HDR_GENERATION, HDR_MUX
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
    worker.worker_event.emit(FilePhaseProgress(str(a), HDR_GENERATION, 25, 30, 250, 1000))
    qtbot.waitUntil(lambda: widget.phase_progress.value() == 25)
    assert widget.progress.value() == 0
    assert widget.phase_progress.text() == "HDR+ Generierung · 25% · 250/1.000 Bilder"
    worker.worker_event.emit(FilePhaseProgress(str(a), HDR_MUX))
    qtbot.waitUntil(lambda: widget.phase_progress.text() == HDR_MUX)
    worker.progress.emit(1)
    qtbot.waitUntil(lambda: widget.phase_progress.isHidden() and widget.progress.value() == 1)


def test_retry_selects_only_failed_metadata_rows(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(hdr_metadata_widget, "app_qsettings", lambda: None)
    widget = hdr_metadata_widget.HDRMetadataWidget()
    qtbot.addWidget(widget)
    succeeded, failed = (tmp_path / name for name in ("succeeded.mkv", "failed.mkv"))
    for path in (succeeded, failed):
        path.write_bytes(b"video")
    widget._add_paths([str(succeeded), str(failed)])
    monkeypatch.setattr(hdr_metadata_widget, "start_utility_worker", lambda *_args: None)
    widget._start()
    worker = widget._worker
    worker.file_outcome.emit(str(succeeded), "Gespeichert", str(succeeded))
    worker.file_outcome.emit(str(failed), "Fehler", "Speicherplatz")
    worker.finished.emit()
    qtbot.waitUntil(widget.retry_button.isEnabled)
    assert widget.files.item(0).text() == "Gespeichert · succeeded.mkv"
    assert "Speicherplatz" in widget.files.item(1).toolTip()
    widget.retry_button.click()
    assert tuple(map(Path, widget._worker.files)) == (failed,)
    assert widget.files.item(0).text() == "Gespeichert · succeeded.mkv"
    assert not widget.retry_button.isEnabled()


def test_metadata_folder_intake_adds_supported_files_recursively(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(hdr_metadata_widget, "app_qsettings", lambda: None)
    widget = hdr_metadata_widget.HDRMetadataWidget()
    qtbot.addWidget(widget)
    media = tmp_path / "season"
    media.mkdir()
    for path in (media / "a.mkv", media / "b.mp4", media / "skip.avi", tmp_path / "poster.png"):
        path.write_bytes(b"video")
    widget._scan_paths([str(tmp_path), str(media)])
    assert not widget.start_button.isEnabled()
    assert widget.iter_shutdown_workers()
    qtbot.waitUntil(lambda: not widget._intake.busy)
    assert widget.start_button.isEnabled()
    assert {widget.files.item(i).text() for i in range(widget.files.count())} == {"a.mkv", "b.mp4"}
    assert "2 hinzugefügt" in widget._intake.status.text()


def test_metadata_folder_intake_can_cancel_without_adding_pending_files(qtbot, tmp_path, monkeypatch):
    from threading import Event
    from dragontools.gui import video_folder_intake

    entered, finish = Event(), Event()

    def wait_in_scan(_folder, *, should_stop, **_kwargs):
        entered.set()
        if finish.wait(5) and not should_stop():
            yield str(tmp_path / "pending.mkv")

    monkeypatch.setattr(video_folder_intake, "walk_video_files", wait_in_scan)
    monkeypatch.setattr(hdr_metadata_widget, "app_qsettings", lambda: None)
    widget = hdr_metadata_widget.HDRMetadataWidget()
    qtbot.addWidget(widget)
    widget._scan_paths([str(tmp_path)])
    try:
        qtbot.waitUntil(entered.is_set)
        widget._intake.cancel_button.click()
    finally:
        finish.set()
    qtbot.waitUntil(lambda: not widget._intake.busy)
    assert widget.files.count() == 0
    assert "Einlesen abgebrochen" in widget._intake.status.text()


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
    monkeypatch.setattr(module.HDRMetadataRemuxService, "remux", lambda _service, source, *_a, **_kw: SimpleNamespace(
        output=source if source == successful else None, duration_s=3600,
    ))
    enqueued, logs = [], []
    worker.move_scheduled.connect(enqueued.append)
    worker.log_line.connect(logs.append)
    worker.run()
    qapp.processEvents()
    saved, = scheduled_moves.scheduled_move_runs()
    assert len(enqueued) == 1 and enqueued[0]["run_id"] == saved["run_id"]
    assert saved["timing"] == timing and saved["deadline"] == run["deadline"]
    assert saved["conversion_finished"]
    ready, blocked = scheduled_moves.prepare_scheduled_resume(saved)
    assert not blocked and list(ready) == [str(successful)]
    assert any("Videolaufzeit" in line for line in logs)
    assert any("Gesamtdauer" in line for line in logs)


@pytest.mark.parametrize("abort", [False, True])
def test_three_metadata_files_run_together_and_share_batch_cancellation(qtbot, tmp_path, monkeypatch, abort):
    from queue import Queue
    from threading import Event
    from dragontools.worker import hdr_metadata_thread as module

    entered, finish = Queue(), Event()
    paths = [tmp_path / f"film-{index}.mkv" for index in range(4)]
    for path in paths:
        path.write_bytes(b"fixture")

    def remux(service, source, output, **options):
        assert options["hdr10plus"] and options["dv81"]
        entered.put((source, service.worker))
        assert finish.wait(5)
        if service.worker.abort_requested:
            raise RuntimeError("cancelled")
        return SimpleNamespace(output=output, duration_s=None)

    monkeypatch.setattr(module.HDRMetadataRemuxService, "remux", remux)
    worker = module.HDRMetadataThread(
        paths, tools=SimpleNamespace(hdr10plus_tool="", dovi_tool=""),
        hdr10plus=True, dv81=True, encoder_options={}, replace_original=False,
    )
    outcomes, progress = [], []
    worker.file_outcome.connect(lambda path, status, _details: outcomes.append((Path(path), status)))
    worker.progress.connect(progress.append)
    try:
        with qtbot.waitSignal(worker.finished, timeout=8000):
            worker.start()
            qtbot.waitUntil(lambda: entered.qsize() == 3)
            active = [entered.get_nowait() for _ in range(3)]
            assert {path for path, _owner in active} == set(paths[:3])
            assert len({id(owner) for _path, owner in active}) == 3
            if abort:
                worker.request_abort()
                assert all(owner.abort_requested for _path, owner in active)
            finish.set()
    finally:
        finish.set()
        assert worker.wait(6000)
    assert progress == list(range(1, (3 if abort else 4) + 1))
    assert dict(outcomes) == dict.fromkeys(paths[:3] if abort else paths, "Abgebrochen" if abort else "Gespeichert")
