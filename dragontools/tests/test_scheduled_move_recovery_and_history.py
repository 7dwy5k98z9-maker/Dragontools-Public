from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from dragontools.core.job_history import export_job_history, history_move_label, load_job_history
from dragontools.core.job_journal import JobJournal
from dragontools.core.scheduled_moves import (
    claim_scheduled_run, prepare_scheduled_resume, resume_move_context, save_scheduled_output,
    scheduled_due, scheduled_move_runs, update_scheduled_run, update_scheduled_target,
)


def _queued(tmp_path):
    source = tmp_path / "source" / "Film.mkv"
    source.parent.mkdir()
    source.write_bytes(b"finished movie")
    companion = source.with_suffix(".de.srt")
    companion.write_text("subtitle", encoding="utf-8")
    target = tmp_path / "movies"
    target.mkdir()
    journal = JobJournal.start(files=[str(source)], codec="h265", mode="convert", root=tmp_path)
    return source, companion, target, journal


def _schedule(journal, target, *, deadline=None, finished=True):
    return dict(
        run_id=journal.data["run_id"], codec="h265", pid=0, timing="at_time",
        deadline=deadline.isoformat() if deadline else None, conversion_finished=finished,
        target_paths={"film": str(target)}, conflict_mode="skip", episode_replacement_mode="auto",
    )


@pytest.mark.parametrize("changed", ["source", "companion", "target_directory", "late_target"])
def test_saved_move_rejects_changed_files_and_destinations(tmp_path, changed):
    source, companion, target, journal = _queued(tmp_path)
    run = _schedule(journal, target)
    save_scheduled_output(run, str(source), str(source), [str(companion)], str(target), root=tmp_path)
    if changed == "source":
        source.write_bytes(b"another file")
    elif changed == "companion":
        companion.unlink()
    elif changed == "target_directory":
        target.rename(tmp_path / "retained_target")
        target.mkdir()
    else:
        (target / source.name).write_bytes(b"late collision")

    saved, = scheduled_move_runs(tmp_path)
    ready, blocked = prepare_scheduled_resume(saved, root=tmp_path)
    assert not ready and str(source) in blocked
    assert source.exists()


def test_target_edits_and_cancellation_survive_restart(tmp_path):
    source, companion, target, journal = _queued(tmp_path)
    destination = target / "new subfolder"
    run = _schedule(journal, target)
    save_scheduled_output(run, "original.mkv", str(source), [str(companion)], str(target), root=tmp_path)
    update_scheduled_target(run["run_id"], str(source), str(destination), root=tmp_path)

    saved, = scheduled_move_runs(tmp_path)
    ready, blocked = prepare_scheduled_resume(saved, root=tmp_path)
    assert not blocked
    context = resume_move_context(saved, ready)
    assert context["planned_targets"][str(source)]["target"] == str(destination)
    assert context["sidecar_outputs_by_video"][str(source)] == [str(companion)]
    update_scheduled_run(run["run_id"], remove=("original.mkv",), root=tmp_path)
    assert not scheduled_move_runs(tmp_path)
    assert source.read_bytes() == b"finished movie"


def test_unavailable_target_can_resume_later_without_authorizing_a_late_conflict(tmp_path, monkeypatch):
    from dragontools.core import scheduled_moves

    source, _companion, target, job = _queued(tmp_path)
    run = _schedule(job, target)

    def offline(_path):
        raise OSError("Ziel offline")

    with monkeypatch.context() as patch:
        patch.setattr(scheduled_moves, "_anchor", offline)
        save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    saved, = scheduled_move_runs(tmp_path)
    ready, blocked = prepare_scheduled_resume(saved, root=tmp_path)
    assert not blocked and ready[str(source)]["anchor"]

    (target / source.name).write_bytes(b"late collision")
    ready, blocked = prepare_scheduled_resume(saved, root=tmp_path)
    assert not ready and str(source) in blocked


def test_ntfs_schedule_rejects_rewritten_bytes_with_original_timestamp(tmp_path):
    source, _companion, target, journal = _queued(tmp_path)
    run = _schedule(journal, target)
    save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    saved, = scheduled_move_runs(tmp_path)
    entry, = saved["files"].values()
    if entry["change_stamp"] is None:
        pytest.skip("NTFS-Änderungszeit steht nicht zur Verfügung.")
    before = source.stat()
    source.write_bytes(b"changed movie!")
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert source.stat().st_size == before.st_size
    ready, blocked = prepare_scheduled_resume(saved, root=tmp_path)
    assert not ready and str(source) in blocked


def test_move_journal_owns_an_interrupted_transfer(tmp_path):
    from dragontools.core.move_journal import MoveJournal

    source, companion, target, journal = _queued(tmp_path)
    run = _schedule(journal, target)
    save_scheduled_output(run, str(source), str(source), [str(companion)], str(target), root=tmp_path)
    move = MoveJournal.start(files=[str(source)], root=tmp_path)
    move.start_file(str(source), target_dir=str(target))
    saved, = scheduled_move_runs(tmp_path)
    available, blocked = prepare_scheduled_resume(saved, root=tmp_path)

    assert not available and "Move-Journal" in blocked[str(source)]
    assert source.exists()


def test_scheduled_move_companion_recovery_is_bound_to_committed_video(tmp_path):
    from dragontools.core.move_journal import MoveJournal, build_move_resume_plan
    from dragontools.core.transaction_identity import move_path_receipt

    source, companion, target, job = _queued(tmp_path)
    run = _schedule(job, target)
    save_scheduled_output(run, str(source), str(source), [str(companion)], str(target), root=tmp_path)
    saved, = scheduled_move_runs(tmp_path)
    ready, _ = prepare_scheduled_resume(saved, root=tmp_path)
    context = resume_move_context(saved, ready)
    move = MoveJournal.start(
        files=[str(source)], planned_targets=context["planned_targets"],
        sidecar_outputs_by_video=context["sidecar_outputs_by_video"], root=tmp_path,
    )
    destination = target / source.name
    original = move_path_receipt(source)
    source.rename(destination)
    committed = move_path_receipt(destination)
    move.set_commit_proof(str(source), original, committed)
    move.mark_video_committed(str(source), dest_path=str(destination))

    resume = build_move_resume_plan(move.data)
    assert resume["files"] == [str(destination)]
    entry = resume["planned_targets"][str(destination)]
    assert entry["resume_video_receipt"] == committed
    assert entry["job_origin"]["run_id"] == run["run_id"]
    assert "scheduled_entry" not in entry


def test_live_owner_cannot_be_claimed_in_another_process(tmp_path, monkeypatch):
    from dragontools.core import scheduled_moves

    source, _companion, target, journal = _queued(tmp_path)
    run = _schedule(journal, target)
    run["pid"] = os.getpid()
    save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    monkeypatch.setattr(scheduled_moves, "recovery_may_run", lambda *_: False)

    assert claim_scheduled_run(run["run_id"], root=tmp_path) is None
    saved, = scheduled_move_runs(tmp_path)
    assert saved["pid"] == os.getpid()


def test_interrupted_after_all_plan_requires_an_explicit_restart(tmp_path, monkeypatch, qtbot):
    from PyQt6.QtWidgets import QMainWindow
    from dragontools.core import scheduled_moves
    from dragontools.gui.scheduled_move_recovery import ScheduledMoveRecovery

    source, _companion, target, journal = _queued(tmp_path)
    run = dict(_schedule(journal, target, finished=False), timing="all")
    save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    monkeypatch.setattr(scheduled_moves, "app_documents_dir", lambda root=None: tmp_path)
    window = QMainWindow()
    qtbot.addWidget(window)
    controller = ScheduledMoveRecovery(window, lambda _codec: pytest.fail("Unfinished all-files plan started automatically"))
    controller.startup()
    controller._tick()
    assert source.exists()
    assert len(scheduled_move_runs(tmp_path)) == 1


@pytest.fixture
def retry_controller(tmp_path, monkeypatch, qtbot):
    from PyQt6.QtWidgets import QMainWindow
    from dragontools.core import scheduled_moves
    from dragontools.gui import scheduled_move_recovery as recovery

    window = QMainWindow()
    qtbot.addWidget(window)
    clock = SimpleNamespace(elapsed=100.0)
    monkeypatch.setattr(recovery, "monotonic", lambda: clock.elapsed)
    monkeypatch.setattr(scheduled_moves, "app_documents_dir", lambda root=None: tmp_path)
    widget = SimpleNamespace(can_resume_scheduled_move=lambda: True)
    controller = recovery.ScheduledMoveRecovery(window, lambda _codec: widget)
    yield controller, widget, clock
    controller.suspend()
    for worker in controller.iter_shutdown_workers():
        worker.requestInterruption()
        worker.wait(3000)


@pytest.mark.parametrize(
    ("timing", "change"),
    [("each", None), ("all", None), ("at_time", None), ("all", "source"), ("all", "late_target")],
)
def test_due_schedule_retries_refused_start_and_revalidates(
    tmp_path, qtbot, retry_controller, timing, change,
):
    controller, widget, clock = retry_controller
    source, _companion, target, job = _queued(tmp_path)
    deadline = datetime.now() - timedelta(minutes=1) if timing == "at_time" else None
    run = dict(_schedule(job, target, deadline=deadline), timing=timing)
    run_id = run["run_id"]
    save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    starts = []

    def start_move(files, context):
        assert files == [str(source)]
        assert context["schedule_run_id"] == run_id
        starts.append(clock.elapsed)
        if len(starts) == 1:
            return False
        update_scheduled_run(run_id, remove=files, root=tmp_path)
        return True

    widget.start_scheduled_move = start_move
    controller.startup()
    controller._tick()
    qtbot.waitUntil(lambda: controller._check is None)
    assert starts == [100.0]
    saved, = scheduled_move_runs(tmp_path)
    assert saved["pid"] == 0
    assert controller._timer.isActive()
    assert "Neuer Versuch" in controller.window.statusBar().currentMessage()

    clock.elapsed += 14
    controller._tick()
    assert controller._check is None
    assert starts == [100.0]

    if change == "source":
        source.write_bytes(b"changed before retry")
    elif change == "late_target":
        (target / source.name).write_bytes(b"do not replace")

    clock.elapsed += 1
    controller._tick()
    assert controller._check is not None
    qtbot.waitUntil(lambda: controller._check is None)
    assert not controller._timer.isActive()
    if change is None:
        assert starts == [100.0, 115.0]
        assert not scheduled_move_runs(tmp_path)
    else:
        assert starts == [100.0]
        assert source.exists()
        assert "warten auf Prüfung" in controller.window.statusBar().currentMessage()
        saved, = scheduled_move_runs(tmp_path)
        assert saved["pid"] == 0
        if change == "late_target":
            assert (target / source.name).read_bytes() == b"do not replace"


@pytest.mark.parametrize("consumed_elsewhere", [False, True])
def test_schedule_rechecks_after_another_owner_releases_it(
    tmp_path, monkeypatch, qtbot, retry_controller, consumed_elsewhere,
):
    from dragontools.core import scheduled_moves

    controller, widget, clock = retry_controller
    source, _companion, target, job = _queued(tmp_path)
    run = _schedule(job, target)
    save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    owner = SimpleNamespace(busy=True)
    monkeypatch.setattr(scheduled_moves, "recovery_may_run", lambda *_: not owner.busy)
    starts = []

    def start_move(files, _context):
        starts.extend(files)
        return True

    widget.start_scheduled_move = start_move
    controller.startup()
    controller._tick()
    qtbot.waitUntil(lambda: controller._check is None)
    assert not starts and controller._timer.isActive()

    owner.busy = False
    if consumed_elsewhere:
        update_scheduled_run(run["run_id"], remove=(str(source),), root=tmp_path)
    clock.elapsed += 15
    controller._tick()
    qtbot.waitUntil(lambda: controller._check is None)
    assert starts == ([] if consumed_elsewhere else [str(source)])
    assert not controller._timer.isActive()


def test_move_journal_must_exist_before_waiting_plan_is_consumed(tmp_path, monkeypatch, qtbot):
    from dragontools.core.move_journal import MoveJournal, MoveJournalWriteError
    from dragontools.worker.move_thread import MoveThread

    source, _companion, target, journal = _queued(tmp_path)
    run = _schedule(journal, target)
    save_scheduled_output(run, str(source), str(source), [], str(target), root=tmp_path)
    saved, = scheduled_move_runs(tmp_path)
    ready, _ = prepare_scheduled_resume(saved, root=tmp_path)
    context = resume_move_context(saved, ready)
    worker = MoveThread(
        [str(source)], tv_path=None, anime_path=None, filme_path=str(target),
        planned_targets=context["planned_targets"], move_journal_root=tmp_path,
    )
    with monkeypatch.context() as patch:
        def fail_journal(**_):
            raise MoveJournalWriteError("disk unavailable")

        patch.setattr(MoveJournal, "start", fail_journal)
        with pytest.raises(MoveJournalWriteError):
            worker._start_move_journal([(str(source), source.stat().st_size)])
        assert len(scheduled_move_runs(tmp_path)) == 1
    worker._start_move_journal([(str(source), source.stat().st_size)])
    assert not scheduled_move_runs(tmp_path)
    move, = _read_move_journals(tmp_path)
    assert move["files"][str(source)]["status"] == "queued"
    assert source.exists()


def test_restart_waits_for_local_deadline_and_links_move_to_conversion(tmp_path, monkeypatch, qtbot):
    from PyQt6.QtWidgets import QMainWindow, QTableView
    from dragontools.core import scheduled_moves, transaction_identity
    from dragontools.gui import scheduled_move_recovery as recovery
    from dragontools.gui.job_history_dialog import JobHistoryDialog
    from dragontools.worker.move_thread import MoveThread

    source, companion, target, journal = _queued(tmp_path)
    wall_clock = datetime(2026, 12, 2, 14, 30)
    retry_clock = 100.0
    deadline = wall_clock + timedelta(minutes=5)
    run = _schedule(journal, target, deadline=deadline)
    save_scheduled_output(run, str(source), str(source), [str(companion)], str(target), root=tmp_path)
    journal.finish_file(str(source), output_path=str(source), status="✅", message="=1+1",
                        artifacts={"postprocess": [{"kind": "nfo", "status": "created"}]})
    journal.record_job_report(str(source), {
        "elapsed_s": 1.5, "tools": {"ffmpeg": 1}, "content_reads": 2, "content_bytes": 28,
    })
    journal.finish_run()

    class LocalTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return wall_clock

    monkeypatch.setattr(recovery, "datetime", LocalTime)
    monkeypatch.setattr(recovery, "monotonic", lambda: retry_clock)
    monkeypatch.setattr(scheduled_moves, "app_documents_dir", lambda root=None: tmp_path)
    monkeypatch.setattr(scheduled_moves, "read_active_move_journals",
                        lambda _root=None: _read_move_journals(tmp_path))
    monkeypatch.setattr(transaction_identity, "_content_digest", lambda *_a, **_kw: pytest.fail("SHA read during move"))
    monkeypatch.setattr(MoveThread, "_record_media_library_move", lambda *_a: None)
    workers = []
    completed = []
    starts = []
    window = QMainWindow()
    qtbot.addWidget(window)

    def start_move(files, context):
        starts.append(list(files))
        if len(starts) == 1:
            return False
        worker = MoveThread(
            files, tv_path=None, anime_path=None, filme_path=str(target),
            planned_targets=context["planned_targets"],
            sidecar_outputs_by_video=context["sidecar_outputs_by_video"],
            move_journal_root=tmp_path,
        )
        workers.append(worker)
        worker.finished.connect(lambda: completed.append(worker))
        worker.start()
        return True

    widget = SimpleNamespace(
        can_resume_scheduled_move=lambda: True,
        start_scheduled_move=start_move,
    )
    controller = recovery.ScheduledMoveRecovery(window, lambda _codec: widget)
    controller.startup()
    controller._tick()
    assert not workers
    assert not scheduled_due(run, wall_clock)

    wall_clock += timedelta(minutes=5)
    controller._tick()
    try:
        qtbot.waitUntil(lambda: controller._check is None)
        assert starts == [[str(source)]] and not workers
        assert source.exists()
        retry_clock += 15
        controller._tick()
        qtbot.waitUntil(lambda: len(completed) == 1, timeout=10000)
    finally:
        controller.suspend()
        for worker in workers:
            if worker.isRunning():
                worker.request_abort()
                worker.wait(3000)
    assert starts == [[str(source)], [str(source)]]
    assert len(workers) == 1
    assert (target / source.name).read_bytes() == b"finished movie"
    assert (target / companion.name).exists()
    assert not source.exists()
    assert not scheduled_move_runs(tmp_path)

    row, = load_job_history(tmp_path)
    assert row["input_path"] == str(source)
    assert row["report"]["tools"] == {"ffmpeg": 1}
    assert row["artifacts"]["postprocess"] == [{"kind": "nfo", "status": "created"}]
    assert history_move_label(row) == "Verschoben"
    assert row["moves"][0]["destination"] == str(target / source.name)
    csv_path = tmp_path / "history.csv"
    export_job_history([row], csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        exported, = csv.DictReader(handle, delimiter=";")
    assert exported["Hinweis Konvertierung"] == "'=1+1"
    assert exported["Verschieben"] == "Verschoben"
    history_dialog = JobHistoryDialog(window, root=tmp_path)
    qtbot.addWidget(history_dialog)
    table = history_dialog.findChild(QTableView)
    assert table.model().data(table.model().index(0, 3)) == "Verschoben"


def test_history_filters_and_requeues_failed_conversion_with_saved_profile(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    from dragontools.gui.job_history_dialog import JobHistoryDialog

    failed = str(tmp_path / "failed.mkv")
    pending = str(tmp_path / "pending.mkv")
    journal = JobJournal.start(
        files=[failed, pending], root=tmp_path, codec="h265", mode="convert",
        encoder_profile={"codec": "h265", "crf": 18, "encoder_options": {"encoder": "cpu"}},
        file_overrides={failed: {"processing_mode": "strip_only"}},
    )
    journal.finish_file(failed, status="error")
    journal.finish_file(pending, status="ok", artifacts={"postprocess": [{"kind": "nfo", "status": "error"}]})
    received = []
    dialog = JobHistoryDialog(
        root=tmp_path, requeue=lambda plan: received.append(plan) or {"added": 1},
    )
    qtbot.addWidget(dialog)
    dialog.filter.setCurrentIndex(2)
    assert dialog.model.rowCount() == 1
    assert dialog.model.rows[0]["input_path"] == pending
    assert not dialog.retry.isEnabled()
    dialog.filter.setCurrentIndex(1)
    assert dialog.model.rowCount() == 1
    assert dialog.retry.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    dialog.retry.click()
    plan, = received
    assert plan["files"] == [failed]
    assert plan["file_overrides"][failed]["encoder_profile"]["crf"] == 18
    assert plan["file_overrides"][failed]["processing_mode"] == "strip_only"


def _read_move_journals(root):
    from dragontools.core.move_journal_storage import read_active_move_journals

    return read_active_move_journals(root)
