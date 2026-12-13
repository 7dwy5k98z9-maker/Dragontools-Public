from datetime import datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QSettings, QTime
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QGridLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from dragontools.gui.conversion_move_schedule import MoveTiming, next_move_time
from dragontools.gui.conversion_result_service import ConversionResultService
from dragontools.gui.conversion_session_state import ConversionSessionState
from dragontools.gui.convert_widget_file_queue import ConvertWidgetFileQueueHelper, FileListWidget
from dragontools.gui.convert_widget_layout_options import ConvertWidgetLayoutOptionsMixin
from dragontools.worker.converter_queue_state import ConverterQueueState
from dragontools.worker.worker_contracts import RemoveFileStatus


def test_next_move_time_uses_local_day_and_accepts_current_minute():
    now = datetime(2026, 12, 1, 23, 58, 30)
    assert next_move_time(now, time(23, 58)) == datetime(2026, 12, 1, 23, 58)
    assert next_move_time(now, time(23, 59)) == datetime(2026, 12, 1, 23, 59)
    assert next_move_time(now, time(1, 30)) == datetime(2026, 12, 2, 1, 30)


@pytest.fixture
def run(qtbot, tmp_path):
    owner = QWidget()
    qtbot.addWidget(owner)
    owner.move_cb = QCheckBox(owner)
    owner.move_cb.setChecked(True)
    options = SimpleNamespace(w=owner, default_codec="h265", settings=QSettings(
        str(tmp_path / "settings.ini"), QSettings.Format.IniFormat,
    ))
    ConvertWidgetLayoutOptionsMixin._build_move_timing(options, QGridLayout(owner))
    state = ConversionSessionState()
    state.start_reserved = True
    state.thread = SimpleNamespace(isRunning=lambda: True, abort_requested=False)
    ui = SimpleNamespace(
        move_cb=owner.move_cb, file_list=FileListWidget(owner), pause_btn=QPushButton(owner),
        abort_btn=QPushButton(owner), file_lbl=QLabel(owner), eta_lbl=QLabel(owner),
        progress_bar=QProgressBar(owner),
    )
    start_regular = Mock(return_value=True)

    def start_incremental(files):
        state.move_thread = object()
        return True

    start_partial = Mock(side_effect=start_incremental)
    service = ConversionResultService(
        state=state, ui=ui, log=Mock(), start_move=start_regular, set_start_enabled=Mock(),
        set_queue_edit=Mock(), refresh_queue=Mock(), clear=Mock(), confirm_shutdown=Mock(),
        parent_widget=owner, start_incremental_move=start_partial,
    )
    service.finalize_run = Mock()
    yield SimpleNamespace(owner=owner, settings=options.settings, state=state, ui=ui,
                          service=service, regular=start_regular, partial=start_partial)
    service.end_move_schedule()


def _choose(run, timing):
    combo = run.owner.move_timing_combo
    combo.setCurrentIndex(combo.findData(timing.value))
    run.service.begin_move_schedule()


def test_changes_use_the_next_file_and_explicit_move_overrides_take_precedence(run):
    run.owner.move_cb.setChecked(False)
    _choose(run, MoveTiming.ALL)
    run.service.capture_file_options("keep.mkv")
    run.owner.move_cb.setChecked(True)
    run.service.capture_file_options("move.mkv")
    run.state.file_overrides["explicit.mkv"] = {"move_after_conversion": False}
    run.service.capture_file_options("explicit.mkv")

    for path in ("keep.mkv", "move.mkv", "explicit.mkv"):
        run.service.on_file_result(path, "encoded_" + path, "✅")
    thread = run.state.thread
    run.service.on_finished()

    run.regular.assert_called_once_with(["encoded_move.mkv"], thread)
    run.partial.assert_not_called()


def test_move_all_default_and_time_preference_are_persisted(run):
    assert run.owner.move_timing_combo.currentData() == MoveTiming.ALL.value
    _choose(run, MoveTiming.AT_TIME)
    run.owner.move_time_edit.setTime(QTime(19, 42))
    assert run.settings.value("encoder/h265/move_timing") == "at_time"
    assert run.settings.value("encoder/h265/move_time") == "19:42"
    assert not run.owner.move_time_edit.isHidden()
    _choose(run, MoveTiming.ALL)
    assert run.owner.move_time_edit.isHidden()


def test_converter_options_keep_move_controls_inline_and_profiles_balanced(qtbot, tmp_path):
    options = ConvertWidgetLayoutOptionsMixin()
    options.w = owner = QWidget()
    qtbot.addWidget(owner)
    options.settings = QSettings(str(tmp_path / "layout.ini"), QSettings.Format.IniFormat)
    options.default_codec = "h265"
    options._build_options_section(QVBoxLayout(owner))
    owner.move_cb.setChecked(True)
    combo = owner.move_timing_combo
    clock = owner.move_time_edit
    owner.show()
    combo.setCurrentIndex(combo.findData(MoveTiming.AT_TIME.value))
    QApplication.processEvents()
    # Native and headless Qt use different font metrics and minimum widths.
    narrow_width = max(920, owner.minimumSizeHint().width() + 16)
    wide_width = max(1696, 2 * narrow_width)

    for width in (narrow_width, wide_width):
        owner.resize(width, 300)
        for timing in (MoveTiming.ALL, MoveTiming.AT_TIME):
            combo.setCurrentIndex(combo.findData(timing.value))
            QApplication.processEvents()
            check = owner.move_cb.geometry()
            dropdown = combo.geometry()
            assert check.left() == owner.autocrop_cb.geometry().left()
            assert check.left() > owner.strip_cb.geometry().right()
            assert dropdown.left() > check.right()
            assert abs(check.center().y() - dropdown.center().y()) <= 1
            assert abs(check.center().y() - owner.strip_cb.geometry().center().y()) <= 1
            assert clock.isVisible() == (timing is MoveTiming.AT_TIME)
            if clock.isVisible():
                assert clock.geometry().left() > dropdown.right()
                assert abs(clock.geometry().center().y() - dropdown.center().y()) <= 1
                assert clock.mapTo(owner, clock.rect().topRight()).x() < width
        if width == wide_width:
            assert abs(owner.assist_prof.width() - owner.load_prof.width()) <= 1


def test_move_all_waits_for_conversion_and_uses_output_paths(run):
    _choose(run, MoveTiming.ALL)
    run.service.on_file_result("input.mkv", "encoded.mkv", "✅")
    run.partial.assert_not_called()
    worker = run.state.thread
    run.service.on_finished()
    run.regular.assert_called_once_with(["encoded.mkv"], worker)


@pytest.mark.parametrize("timing", [MoveTiming.EACH, MoveTiming.ALL, MoveTiming.AT_TIME])
def test_move_only_uses_original_and_companions_without_running_conversion(run, qtbot, tmp_path, monkeypatch, timing):
    from dragontools.worker import converter_run_loop
    from dragontools.worker.converter_config import ConverterConfig
    from dragontools.worker.converter_thread import ConverterThread

    path = tmp_path / "source.mkv"
    path.write_bytes(b"untouched media")
    subtitle = path.with_suffix(".de.srt")
    subtitle.write_text("subtitle", encoding="utf-8")
    chapters = path.with_name(path.stem + "_chapters.xml")
    chapters.write_text("<Chapters />", encoding="utf-8")
    trickplay = path.with_suffix(".trickplay")
    trickplay.mkdir()
    companions = sorted(map(str, (subtitle, chapters, trickplay)), key=str.casefold)
    source = str(path)
    overrides = {source: {"processing_mode": "move_only"}}
    run.state.file_overrides.update(overrides)
    worker = ConverterThread([source], ConverterConfig("h265", 22, "medium", "original", True,
                             strip_only=True, file_overrides=overrides))
    monkeypatch.setattr(worker._runtime_builder, "initialize", Mock())
    conversion = Mock(side_effect=AssertionError("conversion must not run"))
    monkeypatch.setattr(worker._file_executor, "execute", conversion)
    monkeypatch.setattr(converter_run_loop, "quick_video_resolution",
                        Mock(side_effect=AssertionError("no per-file FFprobe")))
    with qtbot.waitSignal(worker.file_result, timeout=5000) as completed:
        worker.start()
    assert worker.wait(5000)
    assert completed.args == [source, source, "✅"]
    conversion.assert_not_called()
    assert path.read_bytes() == b"untouched media"
    assert worker._sidecar_outputs[source] == companions

    _choose(run, timing)
    # The GUI still owns the artifact snapshot while the other workers are active.
    run.state.thread._sidecar_outputs = worker._sidecar_outputs
    if timing is MoveTiming.AT_TIME:
        run.service._move_schedule.deadline = datetime.now() + timedelta(hours=1)
    run.service.on_file_result(*completed.args)
    assert run.state.fertig == {source}
    assert run.state.sidecar_outputs_by_video[source] == companions
    if timing is MoveTiming.EACH:
        run.partial.assert_called_once_with([source])
    else:
        run.partial.assert_not_called()
        if timing is MoveTiming.ALL:
            conversion_thread = run.state.thread
            run.service.on_finished()
            run.regular.assert_called_once_with([source], conversion_thread)
        else:
            run.service._move_schedule.deadline = datetime.now() - timedelta(seconds=1)
            run.service.on_move_schedule_tick()
            run.partial.assert_called_once_with([source])


def test_move_only_without_automatic_move_remains_ready_for_manual_move(run, tmp_path):
    from dragontools.gui.conversion_run_finalizer import ConversionRunFinalizerMixin

    run.ui.shut_cb = QCheckBox(run.owner)
    run.owner.move_cb.setChecked(False)
    run.service.begin_move_schedule()
    source = str(tmp_path / "move-only.mkv")
    run.ui.file_list.add_path(source)
    run.state.file_overrides[source] = {"processing_mode": "move_only"}
    run.service.finalize_run = ConversionRunFinalizerMixin.finalize_run.__get__(run.service)
    run.service._show_run_summary_dialog = Mock(return_value=[])
    run.service.on_file_result(source, source, "✅")
    run.service.on_finished()

    assert run.state.fertig == {source}
    assert run.ui.file_list.get_paths() == [source]
    run.partial.assert_not_called()
    run.regular.assert_not_called()
    run.service._clear.assert_not_called()


def test_each_file_waits_for_pending_postprocessing_and_serializes_moves(run):
    from dragontools.core.result_status import POSTPROCESS_PENDING_STATUS

    _choose(run, MoveTiming.EACH)
    run.service.on_file_result("input-a.mkv", "encoded-a.mkv", POSTPROCESS_PENDING_STATUS)
    run.partial.assert_not_called()
    run.service.on_file_result("input-a.mkv", "encoded-a.mkv", "✅")
    run.partial.assert_called_once_with(["encoded-a.mkv"])
    run.service.on_file_result("input-b.mkv", "encoded-b.mkv", "✅")
    worker = run.state.thread
    run.service.on_finished()
    run.regular.assert_not_called()

    run.state.consume_moved_output("encoded-a.mkv")
    run.state.move_thread = None
    run.service.on_incremental_move_finished()
    run.regular.assert_called_once_with(["encoded-b.mkv"], worker)


def test_last_output_moves_when_worker_stops_during_incremental_handoff(run):
    _choose(run, MoveTiming.EACH)
    worker = run.state.thread

    def finish_during_handoff(_files):
        worker.isRunning = lambda: False
        return False

    run.partial.side_effect = finish_during_handoff
    run.service.on_file_result("input.mkv", "encoded.mkv", "✅")
    run.service.on_finished()

    run.partial.assert_called_once_with(["encoded.mkv"])
    run.regular.assert_called_once_with(["encoded.mkv"], worker)
    assert run.state.move_error_count == 0


def test_timed_move_waits_after_encode_and_fires_from_timer(run, qtbot):
    _choose(run, MoveTiming.AT_TIME)
    schedule = run.service._move_schedule
    schedule.deadline = datetime.now() + timedelta(hours=1)
    run.service.on_file_result("input.mkv", "encoded.mkv", "✅")
    run.partial.assert_not_called()
    worker = run.state.thread
    worker.isRunning = lambda: False
    run.service.on_finished()
    run.regular.assert_not_called()
    assert run.state.start_reserved and run.state.waiting_for_scheduled_move
    assert run.ui.abort_btn.isEnabled()
    assert "Verschieben geplant" in run.ui.file_lbl.text()

    schedule.deadline = datetime.now() - timedelta(seconds=1)
    qtbot.waitUntil(lambda: run.regular.called, timeout=2500)
    run.regular.assert_called_once_with(["encoded.mkv"], worker)
    assert not run.state.waiting_for_scheduled_move


def test_cancel_clock_wait_keeps_completed_outputs_available(run):
    _choose(run, MoveTiming.AT_TIME)
    run.service._move_schedule.deadline = datetime.now() + timedelta(hours=1)
    run.service.on_file_result("input.mkv", "encoded.mkv", "✅")
    worker = run.state.thread
    run.service.on_finished()
    assert run.service.cancel_move_wait()
    run.service.finalize_run.assert_called_once_with(
        worker, move_log=[], move_ok=0, move_errors=0, keep_move_queue=True, did_shutdown=True,
    )
    assert run.state.fertig == {"encoded.mkv"}
    assert not run.state.start_reserved
    run.regular.assert_not_called()


def test_timed_move_takes_ready_files_at_deadline_then_moves_later_outputs(run):
    _choose(run, MoveTiming.AT_TIME)
    schedule = run.service._move_schedule
    schedule.deadline = datetime.now() + timedelta(hours=1)
    run.service.on_file_result("input-a.mkv", "encoded-a.mkv", "✅")
    run.partial.assert_not_called()
    schedule.deadline = datetime.now() - timedelta(seconds=1)
    run.service.on_move_schedule_tick()
    run.partial.assert_called_once_with(["encoded-a.mkv"])

    run.state.consume_moved_output("encoded-a.mkv")
    run.state.move_thread = None
    run.service.on_file_result("input-a.mkv", "encoded-a.mkv", "✅")
    assert not run.state.fertig
    run.service.on_file_result("input-b.mkv", "encoded-b.mkv", "✅")
    assert run.partial.call_count == 2
    run.partial.assert_called_with(["encoded-b.mkv"])


def test_clear_waiting_keeps_active_and_postprocessing_jobs_and_their_move_targets(run, tmp_path):
    _choose(run, MoveTiming.EACH)
    current, waiting, post, just_started, output = (
        str(tmp_path / name) for name in ("current.mkv", "waiting.mkv", "post.mkv", "just-started.mkv", "encoded.mkv")
    )
    for path in (current, waiting, post, just_started):
        assert run.ui.file_list.add_path(path)
        run.state.planned_targets[path] = {"target_dir": "library"}
    run.state.pending_postprocess_inputs.add(post)
    worker = run.state.thread
    worker.is_current = lambda path: path == current
    worker.remove_file = Mock()
    worker.remove_waiting_file = Mock(side_effect=[RemoveFileStatus.REMOVED, RemoveFileStatus.CURRENT])
    helper = ConvertWidgetFileQueueHelper(
        parent_widget=run.owner, file_list=run.ui.file_list, state=run.state, log=Mock(),
        guard_queue_edit_allowed=lambda _action: True, maybe_preflight_new_files=Mock(),
        reset_progress_ui=Mock(),
    )
    helper.clear()

    assert run.ui.file_list.get_paths() == [current, post, just_started]
    assert not run.state.pending_remove_paths
    worker.remove_file.assert_not_called()
    run.service.on_file_result(current, output, "✅")
    run.partial.assert_called_once_with([output])
    assert run.state.planned_targets[output] == {"target_dir": "library"}


def test_worker_remove_waiting_does_not_mark_current_file_for_deferred_removal():
    queue = ConverterQueueState(["waiting.mkv"])
    queue.current_file = "current.mkv"
    queue.done_files.add("just-finished.mkv")
    log = Mock()
    assert queue.remove_file("current.mkv", log, preserve_active=True) == RemoveFileStatus.CURRENT
    assert queue.remove_file("just-finished.mkv", log, preserve_active=True) == RemoveFileStatus.CURRENT
    assert queue.remove_file("waiting.mkv", log, preserve_active=True) == RemoveFileStatus.REMOVED
    assert not queue.pending_remove_files
