# -*- coding: utf-8 -*-
"""Fassade für Datei-Ergebnisse und Abschluss eines Konvertierungslaufs."""
from __future__ import annotations

from ..core.move_log_naming import move_log_stamp
from ..core.path_syntax import path_compare_key

from datetime import datetime
from typing import TYPE_CHECKING, Callable

from PyQt6.QtCore import QTimer

from .conversion_move_schedule import ConversionMoveSchedule, MoveTiming, next_move_time
from .conversion_scheduled_storage import change_scheduled_output, scheduled_run_context
from .conversion_result_file_events import ConversionResultFileEventsMixin
from .conversion_result_finish import ConversionResultFinishMixin
from .conversion_run_finalizer import ConversionRunFinalizerMixin
from .conversion_session_state import ConversionSessionState

if TYPE_CHECKING:
    from .convert_widget_layout import ConvertWidgetUI


class ConversionResultService(
    ConversionResultFileEventsMixin,
    ConversionResultFinishMixin,
    ConversionRunFinalizerMixin,
):
    """Schmale DI-Fassade; Result-, Finish- und Finalizerlogik sind getrennt."""

    def __init__(
        self,
        *,
        state: ConversionSessionState,
        ui: ConvertWidgetUI,
        log: Callable,
        start_move: Callable,
        set_start_enabled: Callable,
        set_queue_edit: Callable,
        refresh_queue: Callable,
        clear: Callable,
        confirm_shutdown: Callable,
        parent_widget=None,
        requeue_files: Callable[[list[str]], None] | None = None,
        notifications=None,
        start_incremental_move: Callable[[list[str]], bool] | None = None,
        get_target_paths: Callable | None = None,
    ) -> None:
        self._state = state
        self._ui = ui
        self._log = log
        self._start_move = start_move
        self._set_start_enabled = set_start_enabled
        self._set_queue_edit = set_queue_edit
        self._refresh_queue = refresh_queue
        self._clear = clear
        self._confirm_shutdown = confirm_shutdown
        self._parent_widget = parent_widget
        self._requeue_files = requeue_files
        self._notifications = notifications
        self._start_incremental_move = start_incremental_move
        self._get_target_paths = get_target_paths
        self._move_schedule: ConversionMoveSchedule | None = None
        self._file_move_plans = {}
        self._output_move_plans = {}
        self._scheduled_runs_by_plan = {}
        self._move_deadlines = {}
        self._move_timer = None
        self._finish_waiting_for_move = False
        if start_incremental_move is not None:
            self._move_timer = QTimer(parent_widget)
            self._move_timer.setInterval(1000)
            self._move_timer.timeout.connect(self.on_move_schedule_tick)
        self._on_file_progress_impl: Callable | None = None
        self._terminal_result_handler: Callable[[str, str, str], None] | None = None

    def set_file_progress_handler(self, handler: Callable) -> None:
        self._on_file_progress_impl = handler

    def set_terminal_result_handler(self, handler: Callable[[str, str, str], None] | None) -> None:
        self._terminal_result_handler = handler

    def notify_terminal_result(self, input_path: str, output_path: str, status: str) -> None:
        handler = self._terminal_result_handler
        if handler is not None:
            handler(input_path, output_path, status)

    def on_file_progress(self, path: str, pct: int, eta_s) -> None:
        if self._on_file_progress_impl is not None:
            self._on_file_progress_impl(path, pct, eta_s)

    def begin_move_schedule(self) -> None:
        if self._move_timer is None:
            return
        self.end_move_schedule()
        timing, deadline = self._read_move_plan(self._ui.move_cb.isChecked())
        if timing == MoveTiming.AT_TIME:
            self._move_timer.start()
        self._move_schedule = ConversionMoveSchedule(timing, deadline)
        self._state.move_log_context = {
            "timing": timing.value if timing else None,
            "deadline": deadline.isoformat() if deadline else None,
            "stamp": move_log_stamp(datetime.now()),
        }
        if self._get_target_paths is not None:
            self._state.scheduled_move_run = scheduled_run_context(
                self._state, self._move_schedule, self._get_target_paths,
            )
            self._scheduled_runs_by_plan[(timing, deadline)] = self._state.scheduled_move_run

    def _read_move_plan(self, enabled):
        if not enabled:
            return None, None
        timing = MoveTiming(self._parent_widget.move_timing_combo.currentData() or MoveTiming.ALL)
        if timing != MoveTiming.AT_TIME:
            return timing, None
        selected = self._parent_widget.move_time_edit.time().toPyTime()
        if selected not in self._move_deadlines:
            self._move_deadlines[selected] = next_move_time(datetime.now(), selected)
        return timing, self._move_deadlines[selected]

    def capture_file_options(self, path: str) -> None:
        if self._move_schedule is None:
            return
        override = self._state.file_overrides.get(path) or {}
        enabled = override.get("move_after_conversion")
        if not isinstance(enabled, bool):
            enabled = self._ui.move_cb.isChecked()
        plan = self._read_move_plan(enabled)
        self._file_move_plans[path_compare_key(path)] = plan
        if plan[0] == MoveTiming.AT_TIME and self._move_timer is not None:
            self._move_timer.start()

    def assign_move_plan_to_output(self, input_path, output_path):
        plan = self._file_move_plans.get(path_compare_key(input_path))
        if plan is None:
            return
        self._output_move_plans[output_path] = plan
        if plan not in self._scheduled_runs_by_plan:
            timing, deadline = plan
            context = None
            if timing and self._get_target_paths is not None:
                context = scheduled_run_context(
                    self._state, ConversionMoveSchedule(timing, deadline), self._get_target_paths,
                    suffix=f"_move{len(self._scheduled_runs_by_plan)}",
                )
            self._scheduled_runs_by_plan[plan] = context
        self._state.scheduled_move_run_by_output[output_path] = self._scheduled_runs_by_plan[plan]

    def _move_groups(self):
        groups = {}
        schedule = self._move_schedule
        for path in schedule.remaining(self._state.fertig):
            plan = self._output_move_plans.get(path, (schedule.timing, schedule.deadline))
            if plan[0] is not None:
                groups.setdefault(plan, []).append(path)
        return groups

    def _select_move_log(self, plan):
        timing, deadline = plan
        self._state.move_log_context.update(
            timing=timing.value, deadline=deadline.isoformat() if deadline else None,
        )

    def move_files_at_end(self):
        groups = self._move_groups()
        now = datetime.now()
        for plan, files in groups.items():
            if plan[1] is not None and plan[1] > now:
                continue
            self._select_move_log(plan)
            if len(groups) == 1:
                return files, None
            self._move_schedule.attempted.update(files)
            if self._start_incremental_move(files, after_conversion=True):
                return [], None
        deadlines = [plan[1] for plan in groups if plan[1] is not None and plan[1] > now]
        return [], min(deadlines, default=None)

    def end_move_schedule(self) -> None:
        if self._move_timer is not None:
            self._move_timer.stop()
            self._state.waiting_for_scheduled_move = False
        self._move_schedule = None
        self._file_move_plans.clear()
        self._output_move_plans.clear()
        self._scheduled_runs_by_plan.clear()
        self._move_deadlines.clear()
        self._finish_waiting_for_move = False

    def on_move_schedule_tick(self) -> None:
        schedule = self._move_schedule
        if schedule is not None and self._file_move_plans:
            self._tick_file_move_plans(schedule)
            return
        if schedule is None or schedule.timing in {None, MoveTiming.ALL}:
            return
        if not schedule.due(datetime.now()):
            return
        if self._move_timer is not None:
            self._move_timer.stop()
        schedule.deadline = None
        if self._state.move_thread is not None:
            return
        if schedule.conversion_finished:
            self.on_finished()
            return
        thread = self._state.thread
        if not (thread and thread.isRunning()) or getattr(thread, "abort_requested", False):
            return
        files = schedule.remaining(self._state.fertig)
        # If conversion finishes during this hand-off, the regular move at
        # the end of the run still owns these files.
        if files and self._start_incremental_move(files):
            schedule.attempted.update(files)

    def _tick_file_move_plans(self, schedule) -> None:
        if self._state.move_thread is not None:
            return
        groups = self._move_groups()
        now = datetime.now()
        if schedule.conversion_finished:
            if any(deadline is None or deadline <= now for _, deadline in groups):
                self.on_finished()
            return
        thread = self._state.thread
        if not (thread and thread.isRunning()) or getattr(thread, "abort_requested", False):
            return
        for plan, files in groups.items():
            timing, deadline = plan
            if timing == MoveTiming.ALL or (deadline is not None and deadline > now):
                continue
            self._select_move_log(plan)
            if self._start_incremental_move(files):
                schedule.attempted.update(files)
            break

    def on_move_output_ready(self, path: str) -> None:
        if self._move_schedule is not None:
            self._move_schedule.attempted.discard(path)
            self.on_move_schedule_tick()

    def on_incremental_move_finished(self) -> None:
        if self._finish_waiting_for_move or (self._move_schedule and self._move_schedule.conversion_finished):
            self.on_finished()
        else:
            self.on_move_schedule_tick()

    def cancel_move_wait(self) -> bool:
        if self._move_schedule is None or not self._state.waiting_for_scheduled_move or self._state.move_thread is not None:
            return False
        self._log("⏹ Geplantes Verschieben abgebrochen. Fertige Dateien bleiben in der Warteschlange.", "warn")
        self._state.watch_intake_blocked = True
        change_scheduled_output(self._state, self._log, cancel=True)
        self.end_move_schedule()
        self._finalize_without_move(self._state.thread, keep_move_queue=True)
        return True
