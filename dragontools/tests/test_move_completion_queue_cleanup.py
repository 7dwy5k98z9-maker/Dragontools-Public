"""Real Qt completion-dialog regression after an already committed file move."""
from pathlib import Path
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock

import pytest

pytest.importorskip('PyQt6')
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QLabel, QMessageBox, QProgressBar, QPushButton, QWidget

from dragontools.gui.conversion_result_service import ConversionResultService
from dragontools.gui.conversion_session_state import ConversionSessionState
from dragontools.gui.conversion_start_coordinator import ConversionStartCoordinator
from dragontools.gui.convert_widget_file_queue import ConvertWidgetFileQueueHelper, FileListWidget
from dragontools.gui.convert_widget_queue_management import ConvertWidgetQueueManagementMixin
from dragontools.gui.convert_widget_queue_window_actions import ConvertWidgetQueueWindowActionsMixin
from dragontools.gui.convert_widget_runtime_ui import ConvertWidgetRuntimeUI
from dragontools.gui.move_regular_lifecycle import RegularMoveLifecycle
from dragontools.gui.run_summary_dialog import RunSummaryDialog
from dragontools.worker.move_thread import MoveThread


class _Owner(ConvertWidgetQueueManagementMixin, QWidget):
    def _refresh_queue_window(self):
        pass

    def _guard_queue_edit_allowed(self, action):
        return self._runtime_ui.guard_queue_edit_allowed(action)

    def _is_queue_blocking_move_active(self):
        return self._runtime_ui.is_queue_blocking_move_active()

    def _set_start_controls_enabled(self, enabled):
        self._runtime_ui.set_start_controls_enabled(enabled)

    def set_queue_edit_enabled(self, enabled):
        self._runtime_ui.set_queue_edit_enabled(enabled)


def _owner(qtbot, monkeypatch):
    owner = _Owner()
    qtbot.addWidget(owner)
    state = owner._state = ConversionSessionState()
    logs, popups = [], []
    owner._log = lambda message, level='info': logs.append((message, level))
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: popups.append(args))
    monkeypatch.setattr('dragontools.gui.run_summary_dialog.install_persistent_window_geometry', lambda *args: None)
    owner.file_list = FileListWidget(owner)
    ui = SimpleNamespace(file_list=owner.file_list, shut_cb=QCheckBox(owner),
                         eta_lbl=QLabel(owner), file_bar=QProgressBar(owner), progress_bar=QProgressBar(owner))
    for name in ('start_btn', 'dv_remux_btn', 'move_only_btn', 'abort_btn', 'pause_btn', 'curlog_btn'):
        setattr(ui, name, QPushButton(owner))
    for name in ('add_files_btn', 'add_folder_btn', 'remove_btn', 'clear_btn'):
        setattr(owner, name, QPushButton(owner))
    owner._runtime_ui = ConvertWidgetRuntimeUI(parent_widget=owner, state=state, ui=ui,
                                               log=owner._log, refresh_queue=lambda: None)
    owner._file_queue = ConvertWidgetFileQueueHelper(
        parent_widget=owner, file_list=owner.file_list, state=state, log=owner._log,
        guard_queue_edit_allowed=owner._guard_queue_edit_allowed,
        maybe_preflight_new_files=lambda _: None, reset_progress_ui=lambda: None)
    return owner, state, ui, logs, popups


@pytest.mark.parametrize('decision', [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
def test_clear_queue_button_confirms_during_conversion(qtbot, monkeypatch, decision):
    owner, state, _ui, _logs, _popups = _owner(qtbot, monkeypatch)
    owner.file_list.add_path('waiting.mkv')
    state.thread = SimpleNamespace(isRunning=lambda: True)
    defaults = []

    def confirm(*args):
        defaults.append(args[-1])
        return decision

    monkeypatch.setattr(QMessageBox, 'question', confirm)
    owner.clear_btn.clicked.connect(owner._confirm_clear_queue)
    owner.clear_btn.click()
    assert defaults == [QMessageBox.StandardButton.No]
    assert bool(owner.file_list.count()) == (decision == QMessageBox.StandardButton.No)


def test_move_abort_option_targets_move_while_conversion_is_running(qtbot):
    from unittest.mock import Mock
    from PyQt6.QtWidgets import QComboBox
    from dragontools.gui.conversion_worker_lifecycle import ConversionWorkerLifecycle

    conversion = SimpleNamespace(isRunning=lambda: True, request_abort=Mock())
    move = SimpleNamespace(isRunning=lambda: True, request_abort=Mock())
    state = SimpleNamespace(thread=conversion, move_thread=move, watch_intake_blocked=False)
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItems(['Sofort abbrechen', 'Nach Datei abbrechen'])
    combo.addItem('Verschieben abbrechen', 'move')
    combo.setCurrentIndex(combo.findData('move'))
    lifecycle = ConversionWorkerLifecycle(
        state=state, ui=SimpleNamespace(abort_combo=combo), log=Mock(),
        set_start_enabled=Mock(), refresh_queue=Mock(), result_service=None,
        progress_presenter=None, default_codec='hevc', collect_encoder_options=Mock(),
    )

    lifecycle.abort()

    move.request_abort.assert_called_once_with('sofort')
    conversion.request_abort.assert_not_called()
    assert not state.watch_intake_blocked


@pytest.mark.parametrize('dialog_action', ['confirm', 'error', 'retry'])
def test_regular_move_modal_completion_clears_missing_source_before_release(qtbot, monkeypatch, tmp_path, dialog_action):
    owner, state, ui, logs, popups = _owner(qtbot, monkeypatch)
    source, destination = tmp_path / 'episode.mkv', tmp_path / 'library' / 'episode.mkv'
    source.write_bytes(b'completed video')
    destination.parent.mkdir()
    owner.file_list.add_path(str(source))
    state.fertig.add(str(source))
    state.file_overrides[str(source)] = {'move': True}
    state.planned_targets[str(source)] = str(destination.parent)
    state.completed_inputs.add(str(source))
    state.run_results[str(source)] = {'input_path': str(source), 'output_path': str(source), 'status': '✅'}
    source.rename(destination)
    failed = tmp_path / 'failed.mkv'
    if dialog_action == 'retry':
        failed.write_bytes(b'input to retry')
        owner.file_list.add_path(str(failed))
        state.run_results[str(failed)] = {'input_path': str(failed), 'status': '❌'}
    worker = SimpleNamespace(isRunning=lambda: True, abort_requested=False, ok_count=1, error_count=0,
                             _move_report_log=[{'source_path': str(source), 'target_path': str(destination), 'ok': True}],
                             log_file_path=None, user_declined_shutdown=False)
    state.move_thread, state.start_reserved = worker, True
    dialog_observations, cleanup_observations = [], []
    actual_exec = RunSummaryDialog.exec
    def finish_dialog(dialog):
        assert state.start_reserved and state.finalization_in_progress
        assert state.move_thread is None
        starter = SimpleNamespace(_state=state, _log=owner._log,
                                  _lifecycle=SimpleNamespace(active_worker=lambda: None))
        assert not ConversionStartCoordinator._claim_start(starter)
        dialog_observations.append(dialog)
        if dialog_action == 'error':
            raise RuntimeError('simulated dialog failure')
        QTimer.singleShot(0, dialog._accept_retry if dialog_action == 'retry' else dialog.accept)
        return actual_exec(dialog)
    monkeypatch.setattr(RunSummaryDialog, 'exec', finish_dialog)
    def clear():
        cleanup_observations.append((state.start_reserved, state.finalization_in_progress))
        owner._clear()
    def requeue(paths):
        assert owner.file_list.count() == 0
        for path in paths:
            owner.file_list.add_path(path)
    service = ConversionResultService(state=state, ui=ui, log=owner._log, start_move=lambda *_: False,
                                      set_start_enabled=owner._set_start_controls_enabled,
                                      set_queue_edit=owner.set_queue_edit_enabled, refresh_queue=lambda: None,
                                      clear=clear, confirm_shutdown=lambda: None, parent_widget=owner,
                                      requeue_files=requeue)
    service._show_replacement_reminders = lambda: None
    lifecycle = RegularMoveLifecycle(state=state, ui=ui, log=owner._log, get_target_paths=lambda: {},
                                     finalize_run=service.finalize_run,
                                     set_start_enabled=owner._set_start_controls_enabled,
                                     set_queue_edit=owner.set_queue_edit_enabled, refresh_queue=lambda: None,
                                     worker_factory=lambda *_: None, on_move_req=lambda *_: None)
    monkeypatch.setattr('dragontools.gui.move_regular_lifecycle.dispatch_after_move', lambda *_: None)
    lifecycle._finish(worker, finished_thread=SimpleNamespace(abort_requested=False, log_file_path=None),
                      moved=True, shutdown=False)
    assert len(dialog_observations) == 1
    assert cleanup_observations == [(True, True)]
    assert popups == []
    assert not any('Warteschlange während Verschieben gesperrt' in message for message, _ in logs)
    assert owner.file_list.get_paths() == ([str(failed)] if dialog_action == 'retry' else [])
    assert not state.fertig and not state.completed_inputs and not state.file_overrides and not state.planned_targets
    assert state.summary_written and not state.finalization_in_progress and not state.start_reserved
    assert state.move_thread is None and worker in state.retired_move_threads
    assert not source.exists() and destination.read_bytes() == b'completed video'
    assert ui.start_btn.isEnabled() and owner.clear_btn.isEnabled()
    lifecycle._finish(worker, finished_thread=None, moved=True, shutdown=False)
    assert len(dialog_observations) == 1 and len(cleanup_observations) == 1


@pytest.mark.parametrize('finalizing,has_move,expected', [
    (False, False, False), (True, False, True), (False, True, False), (True, True, False),
])
def test_queue_guard_distinguishes_start_finalization_and_active_move(qtbot, monkeypatch, finalizing, has_move, expected):
    owner, state, _ui, _logs, popups = _owner(qtbot, monkeypatch)
    state.start_reserved = True
    state.finalization_in_progress = finalizing
    if has_move:
        state.move_thread = SimpleNamespace(isRunning=lambda: True)
    assert owner._guard_queue_edit_allowed('Warteschlange leeren') is expected
    assert len(popups) == (0 if expected else 1)
    assert state.start_reserved


def test_real_move_removes_committed_row_before_later_file_finishes(qtbot, monkeypatch, tmp_path):
    from dragontools.core.logger import DragonLogger

    owner, state, ui, _logs, _popups = _owner(qtbot, monkeypatch)
    monkeypatch.setattr('dragontools.worker.move_thread.create_worker_logger',
                        lambda log_file_path=None, **kwargs: DragonLogger(tmp_path / 'logs', **kwargs))
    monkeypatch.setattr('dragontools.worker.move_result_commit.worker_settings_snapshot',
                        lambda: SimpleNamespace(value=lambda _key, default=None, **_kwargs: default))
    ui.total_lbl = QLabel(owner)
    ui.move_finished_btn = QPushButton(owner)
    queue_window = SimpleNamespace(_state=state, _ui=ui, _queue_window=None)
    def refresh_queue():
        ConvertWidgetQueueWindowActionsMixin._refresh_queue_window(queue_window)
    original = tmp_path / "original.mkv"
    ready = tmp_path / "encoded.mkv"
    later = tmp_path / "later.mkv"
    library = tmp_path / "library"
    library.mkdir()
    for path in (original, ready, later):
        path.write_bytes(b"video")
    for path in (original, later):
        ui.file_list.add_path(str(path))
    state.run_results[str(original)] = {"output_path": str(ready), "status": "ok"}
    state.fertig.update([str(ready), str(later)])
    state.planned_targets.update({str(ready): str(library), str(later): str(library)})

    release_later = Event()
    prepare = MoveThread._prepare_move

    def prepare_with_later_error(self, path, target):
        if path == str(later):
            release_later.wait(6)
            return {"ready": False, "result": {"source_path": path, "ok": False}}
        return prepare(self, path, target)

    monkeypatch.setattr(MoveThread, "_prepare_move", prepare_with_later_error)
    monkeypatch.setattr('dragontools.gui.move_regular_lifecycle.dispatch_after_move', lambda *_: None)
    finalize = Mock()
    lifecycle = RegularMoveLifecycle(
        state=state, ui=ui, log=owner._log, get_target_paths=lambda: {"film": str(library)}, finalize_run=finalize,
        set_start_enabled=owner._set_start_controls_enabled, set_queue_edit=owner.set_queue_edit_enabled,
        refresh_queue=refresh_queue, on_move_req=Mock(),
        worker_factory=lambda *args, **kwargs: MoveThread(*args, **kwargs, move_journal_root=tmp_path),
    )
    conversion = SimpleNamespace(log_file_path=str(tmp_path / "move.log"))
    assert lifecycle.start([str(ready), str(later)], conversion)
    worker = state.move_thread
    assert Path(worker.log_file_path).name.startswith("Verschieben_Kurzlog_")
    try:
        qtbot.waitUntil(lambda: ui.file_list.get_paths() == [str(later)], timeout=4500)
        assert worker.isRunning()
        assert state.fertig == {str(later)}
        assert ui.move_finished_btn.text().endswith("(1)")
        assert original.exists() and (library / ready.name).exists()
        finalize.assert_not_called()
    finally:
        release_later.set()
        worker.wait(8000)
    qtbot.waitUntil(lambda: finalize.called, timeout=2500)
    assert finalize.call_args.kwargs["move_errors"] == 1
    assert ui.file_list.get_paths() == [str(later)]


def test_move_only_uses_pending_encoded_file_instead_of_original(qtbot, monkeypatch, tmp_path):
    owner, state, ui, _logs, _popups = _owner(qtbot, monkeypatch)
    ui.total_lbl = QLabel(owner)
    original = str(tmp_path / "original.mkv")
    ready = str(tmp_path / "encoded.mkv")
    target = str(tmp_path / "library")
    ui.file_list.add_path(original)
    state.run_results[original] = {"output_path": ready, "status": "ok"}
    state.fertig.add(ready)
    state.planned_targets[ready] = target
    state.restored_move_context["target_paths"] = {"film": target}
    preflight = SimpleNamespace(start_move=Mock(return_value=True))
    coordinator = ConversionStartCoordinator(
        state=state, ui=ui, log=owner._log, collect_encoder_options=Mock(), get_target_paths=lambda: {},
        refresh_queue=Mock(), set_start_enabled=Mock(), set_queue_edit=Mock(), preflight=preflight,
        worker_factory=None, lifecycle=SimpleNamespace(active_worker=lambda: None),
        progress_presenter=SimpleNamespace(reset=state.reset_for_run), qt_parent=owner,
    )

    coordinator.start_move_only()

    preflight.start_move.assert_called_once_with([ready], None)
    assert state.run_results[original]["output_path"] == ready
    assert state.fertig == {ready}


def test_context_move_only_keeps_newly_discovered_sidecars_over_an_empty_old_bundle(qtbot, monkeypatch, tmp_path):
    from dragontools.core.conversion_artifacts import ConversionArtifactBundle
    owner, state, ui, _logs, _popups = _owner(qtbot, monkeypatch)
    ui.total_lbl = QLabel(owner)
    video = tmp_path / "Episode.mkv"
    video.write_bytes(b"video")
    chapter = tmp_path / "Episode_chapters.xml"
    chapter.write_bytes(b"chapters")
    trickplay = tmp_path / "Episode.trickplay"
    trickplay.mkdir()
    source, target = str(video), str(tmp_path / "library")
    ui.file_list.add_path(source)
    state.run_results[source] = {"output_path": source, "status": "ok"}
    state.fertig.add(source)
    state.artifacts_by_input[source] = ConversionArtifactBundle(source, source, status="✅")
    state.planned_targets[source] = target
    state.restored_move_context["target_paths"] = {"film": target}
    captured = []
    preflight = SimpleNamespace(start_move=lambda *a, **kw: captured.append(state.sidecars_for_move()) or True)
    coordinator = ConversionStartCoordinator(
        state=state, ui=ui, log=owner._log, collect_encoder_options=Mock(), get_target_paths=lambda: {},
        refresh_queue=Mock(), set_start_enabled=Mock(), set_queue_edit=Mock(), preflight=preflight,
        worker_factory=None, lifecycle=SimpleNamespace(active_worker=lambda: None),
        progress_presenter=SimpleNamespace(reset=state.reset_for_run), qt_parent=owner,
    )
    coordinator.start_move_only((source,))
    assert len(captured) == 1
    assert set(captured[0][source]) == {str(chapter), str(trickplay)}
    assert set(state.artifacts_by_input[source].sidecars) == {str(chapter), str(trickplay)}


@pytest.mark.parametrize(("selection", "accepted"), [((0,), True), ((0, 1), True), ((0, 1), False)])
def test_context_move_only_limits_preflight_and_preserves_other_queue_entries(
    qtbot, monkeypatch, tmp_path, selection, accepted,
):
    from PyQt6.QtWidgets import QDialog
    from dragontools.gui import preflight_dialog

    owner, state, ui, _logs, _popups = _owner(qtbot, monkeypatch)
    ui.total_lbl = QLabel(owner)
    files = [str(tmp_path / name) for name in ("first.mkv", "second.mkv", "remaining.mkv")]
    for path in files:
        ui.file_list.add_path(path)
    remaining = files[-1]
    target = str(tmp_path / "library")
    state.planned_targets[remaining] = str(tmp_path / "other library")
    state.file_overrides[remaining] = {"processing_mode": "strip_only"}
    state.run_results[remaining] = {"output_path": remaining, "status": "ok"}
    state.fertig.add(remaining)
    selected = [files[index] for index in selection]
    preflight = SimpleNamespace(start_move=Mock(return_value=True))

    def dialog(selected_files, **_kwargs):
        assert selected_files == selected
        return SimpleNamespace(
            setWindowTitle=lambda _title: None,
            exec=lambda: QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected,
            get_planned_targets=lambda: dict.fromkeys(selected, target),
            should_save_report=lambda: False,
        )

    monkeypatch.setattr(preflight_dialog, "PreFlightDialog", dialog)
    coordinator = ConversionStartCoordinator(
        state=state, ui=ui, log=owner._log, collect_encoder_options=Mock(), get_target_paths=lambda: {"film": target},
        refresh_queue=Mock(), set_start_enabled=Mock(), set_queue_edit=Mock(), preflight=preflight,
        worker_factory=None, lifecycle=SimpleNamespace(active_worker=lambda: None),
        progress_presenter=SimpleNamespace(reset=state.reset_for_run), qt_parent=owner,
    )
    coordinator.start_move_only(tuple(reversed(selected)))
    assert ui.file_list.get_paths() == files
    assert state.planned_targets[remaining] == str(tmp_path / "other library")
    assert state.file_overrides[remaining] == {"processing_mode": "strip_only"}
    assert state.run_results[remaining]["output_path"] == remaining
    if accepted:
        preflight.start_move.assert_called_once_with(
            selected, None, keep_move_queue=True, move_context={"target_paths": {"film": target}},
        )
        assert state.fertig == {*selected, remaining}
    else:
        preflight.start_move.assert_not_called()
        assert state.fertig == {remaining}
        assert not state.start_reserved


def test_selective_move_journal_handoff_keeps_remaining_sources(tmp_path):
    from dragontools.core.move_journal import MoveJournal, build_move_resume_plan
    from dragontools.core.move_journal_storage import read_move_journal_path, transfer_selected_move_entries

    files = [str(tmp_path / f"{index}.mkv") for index in range(3)]
    old = MoveJournal.start(files=files, root=tmp_path)
    transfer_selected_move_entries(old.path, files[:2])
    data = read_move_journal_path(old.path)
    assert build_move_resume_plan(data)["files"] == files[2:]
    transfer_selected_move_entries(old.path, files[2:])
    assert read_move_journal_path(old.path) is None
