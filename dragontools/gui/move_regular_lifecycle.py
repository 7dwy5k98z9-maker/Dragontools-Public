# -*- coding: utf-8 -*-
from __future__ import annotations

import traceback

from PyQt6.QtCore import QSettings

from ..core.callback_dispatch import invoke_callback
from ..worker.log_dispatch import dispatch_log
from .move_lifecycle_helpers import claim_move_finish, owned_move_callback, remove_moved_queue_row, successful_video_sources
from ..core.settings_app import APP_NAME, APP_ORG
from ..core.settings_storage import (
    DEFAULT_EPISODE_REPLACEMENT_MODE,
    SET_KEY_EPISODE_REPLACEMENT_MODE,
    SET_KEY_MOVE_CONFLICT,
)
from .move_lifecycle_helpers import format_move_eta, merge_restored_target_paths, retire_move_thread
from .jellyfin_refresh_dispatch import dispatch_after_move
from .conversion_scheduled_storage import conversion_move_targets


class RegularMoveLifecycle:
    """Lifecycle eines abschließenden Move-Laufs nach der Konvertierung."""

    def __init__(
        self,
        *,
        state,
        ui,
        log,
        get_target_paths,
        finalize_run,
        set_start_enabled,
        set_queue_edit,
        refresh_queue,
        worker_factory,
        on_move_req,
    ) -> None:
        self._state = state
        self._ui = ui
        self._log = lambda message, level='info': dispatch_log(log, message, level)
        self._get_target_paths = get_target_paths
        self._finalize_run = finalize_run
        self._set_start_enabled = set_start_enabled
        self._set_queue_edit = set_queue_edit
        self._refresh_queue = refresh_queue
        self._worker_factory = worker_factory
        self._on_move_req = on_move_req

    def start(self, files: list[str], finished_thread, *, schedule_context=None,
              keep_move_queue=False, move_context=None) -> bool:
        if self._state.move_thread is not None:
            return False
        move_thread = None
        try:
            self._prepare_ui(files)
            restored_context = schedule_context or move_context
            if restored_context is None:
                restored_context = self._restored_context(finished_thread)
            paths = merge_restored_target_paths(self._get_target_paths(), restored_context)
            conflict_mode = self._conflict_mode(restored_context)
            episode_replacement_mode = self._episode_replacement_mode(restored_context)
            move_thread = self._create_thread(
                files,
                finished_thread=finished_thread,
                paths=paths,
                conflict_mode=conflict_mode,
                episode_replacement_mode=episode_replacement_mode,
                restored_context=restored_context,
                keep_move_queue=keep_move_queue,
            )
            self._wire_thread(move_thread, files, finished_thread, schedule_context=schedule_context,
                              keep_move_queue=keep_move_queue)
            move_thread.start()
            return True
        except Exception:
            self._log("❌ Unbehandelte Ausnahme in start_move()", "error")
            self._log(traceback.format_exc(), "error")
            if self._state.move_thread is move_thread:
                self._state.move_thread = None
            if move_thread is not None:
                retire_move_thread(self._state, move_thread)
            self._state.start_reserved = False
            self._set_start_enabled(True)
            self._set_queue_edit(True)
            self._ui.abort_btn.setEnabled(False)
            self._ui.pause_btn.setEnabled(False)
            self._ui.pause_btn.setText("⏸ Pause")
            self._refresh_queue()
            if finished_thread is not None:
                # Conversion itself succeeded, but the configured post-step did not
                # even start. Finalize as a move error instead of silently reporting
                # a clean run or leaving the session locked.
                try:
                    self._finalize_run(
                        finished_thread,
                        move_log=[],
                        did_shutdown=False,
                        move_ok=0,
                        move_errors=max(1, len(files)),
                    )
                except Exception:
                    self._log("❌ Abschluss nach fehlgeschlagenem Move-Start ist fehlgeschlagen.", "error")
                    self._log(traceback.format_exc(), "error")
            return False

    def _prepare_ui(self, files: list[str]) -> None:
        ui = self._ui
        self._log(f"📦 Verschiebe {len(files)} Datei(en) …")
        ui.file_bar.setValue(100)
        ui.file_bar.setFormat("✅ Konvertierung abgeschlossen")
        ui.eta_lbl.setText("")
        ui.progress_bar.setValue(0)
        ui.total_lbl.setText(f"Gesamt: Verschieben 0/{len(files)}")

    def _restored_context(self, finished_thread) -> dict:
        if finished_thread is not None:
            return {}
        return dict(getattr(self._state, "restored_move_context", {}) or {})

    @staticmethod
    def _conflict_mode(restored_context: dict) -> str:
        return str(restored_context.get("conflict_mode") or "") or QSettings(
            APP_ORG, APP_NAME
        ).value(SET_KEY_MOVE_CONFLICT, "skip", type=str)

    @staticmethod
    def _episode_replacement_mode(restored_context: dict) -> str:
        return str(restored_context.get("episode_replacement_mode") or "") or QSettings(
            APP_ORG, APP_NAME
        ).value(
            SET_KEY_EPISODE_REPLACEMENT_MODE,
            DEFAULT_EPISODE_REPLACEMENT_MODE,
            type=str,
        )

    def _create_thread(
        self,
        files: list[str],
        *,
        finished_thread,
        paths: dict,
        conflict_mode: str,
        episode_replacement_mode: str,
        restored_context: dict,
        keep_move_queue=False,
    ):
        state = self._state
        state.incremental_move_active = False
        move_thread = self._worker_factory(
            files,
            tv_path=paths.get("tv") or None,
            anime_path=paths.get("anime") or None,
            filme_path=paths.get("film") or None,
            shutdown_getter=lambda: not (keep_move_queue or restored_context.get("schedule_run_id")) and self._ui.shut_cb.isChecked(),
            planned_targets=restored_context.get("planned_targets") or conversion_move_targets(state, files),
            conflict_mode=conflict_mode,
            episode_replacement_mode=episode_replacement_mode,
            log_file_path=getattr(finished_thread, "log_file_path", None),
            move_log_context=restored_context if restored_context.get("schedule_run_id") else (
                getattr(state, "move_log_context", {}) if finished_thread is not None else {}
            ),
            sidecar_outputs_by_video=restored_context.get("sidecar_outputs_by_video") or state.sidecars_for_move(),
            supersedes_journal_path=str(restored_context.get("journal_path") or ""),
            companion_resume_sources=dict(restored_context.get("companion_resume_sources") or {}),
            **({"supersede_selected_only": True} if keep_move_queue and restored_context.get("journal_path") else {}),
        )
        state.move_thread = move_thread
        return move_thread

    def _wire_thread(self, move_thread, files: list[str], finished_thread, *, schedule_context=None,
                     keep_move_queue=False) -> None:
        ui = self._ui
        move_thread.log_line.connect(lambda message: invoke_callback(self._log, message))
        move_thread.progress.connect(ui.progress_bar.setValue)
        move_thread.request_user.connect(
            lambda request_id, payload: owned_move_callback(self._state, move_thread,
                self._on_move_req, request_id, dict(payload, _request_worker=move_thread))
        )
        move_thread.file_counted.connect(
            lambda done, total: ui.total_lbl.setText(f"Gesamt: Verschieben {done}/{total}")
        )
        move_thread.move_eta.connect(lambda eta_s: ui.eta_lbl.setText(format_move_eta(eta_s)))
        if hasattr(move_thread, "file_moved"):
            move_thread.file_moved.connect(
                lambda path: owned_move_callback(self._state, move_thread, self._remove_queue_row, path)
            )
        result_signal = getattr(move_thread, "batch_finished", None) or move_thread.finished
        result_signal.connect(
            lambda moved, shutdown, thread=move_thread: self._finish(
                thread,
                finished_thread=finished_thread,
                moved=moved,
                shutdown=shutdown,
                schedule_context=schedule_context,
                keep_move_queue=keep_move_queue,
            )
        )

        self._set_start_enabled(False)
        self._set_queue_edit(False)
        ui.abort_btn.setEnabled(True)
        ui.pause_btn.setEnabled(True)
        ui.pause_btn.setText("⏸ Pause")
        self._refresh_queue()

    def _remove_queue_row(self, path: str) -> None:
        remove_moved_queue_row(self._state, self._ui.file_list, path)
        self._refresh_queue()

    def _finish(self, move_thread, *, finished_thread, moved: bool, shutdown: bool, schedule_context=None,
                keep_move_queue=False) -> None:
        if not claim_move_finish(move_thread):
            return
        if self._state.move_thread is not move_thread:
            retire_move_thread(self._state, move_thread)
            return
        try:
            state = self._state
            ui = self._ui
            aborted = bool(getattr(move_thread, "abort_requested", False))
            move_log = getattr(move_thread, "_move_report_log", [])
            move_ok = getattr(move_thread, "ok_count", 0)
            move_errors = getattr(move_thread, "error_count", 0)
            if not hasattr(move_thread, "file_moved"):
                for path in successful_video_sources(move_log):
                    self._remove_queue_row(path)
            ui.abort_btn.setEnabled(False)
            ui.eta_lbl.setText("")
            if aborted:
                self._log("⏹ Verschieben abgebrochen.", "warn")
            elif move_errors:
                self._log(
                    f"⚠️ Verschieben mit {move_errors} Fehler(n) beendet ({move_ok} OK).",
                    "warn",
                )
            else:
                self._log("✅ Verschoben." if moved else "ℹ️ Nichts verschoben.")

            move_log_path = getattr(move_thread, "log_file_path", None)
            if move_log_path and not getattr(finished_thread, "log_file_path", None):
                state.current_log_path = move_log_path
                ui.curlog_btn.setEnabled(True)

            if move_ok:
                dispatch_after_move(list(move_log or []), self._log)

            user_declined = bool(getattr(move_thread, "user_declined_shutdown", False))
            shutdown_handled = aborted or user_declined
            if state.move_thread is move_thread:
                state.move_thread = None
            retire_move_thread(state, move_thread)
            if schedule_context is not None:
                return
            if not keep_move_queue:
                state.restored_move_context.clear()
            self._finalize_run(
                finished_thread,
                move_log=move_log,
                did_shutdown=shutdown or shutdown_handled or keep_move_queue,
                move_ok=move_ok,
                move_errors=move_errors,
                **({"keep_move_queue": True} if keep_move_queue or (aborted and state.fertig) else {}),
            )
        except Exception:
            self._log("❌ Unbehandelte Ausnahme in _move_done()", "error")
            self._log(traceback.format_exc(), "error")
        finally:
            if schedule_context is not None:
                self._release_scheduled_move(schedule_context["schedule_run_id"])
            # The synchronous start reservation deliberately spans conversion ->
            # move hand-off. Only the terminal move callback may release it.
            if self._state.move_thread is move_thread:
                self._state.move_thread = None
            retire_move_thread(self._state, move_thread)
            self._state.start_reserved = False
            self._set_start_enabled(True)
            self._set_queue_edit(True)
            self._ui.abort_btn.setEnabled(False)
            self._ui.pause_btn.setEnabled(False)
            self._ui.pause_btn.setText("⏸ Pause")
            self._refresh_queue()

    def _release_scheduled_move(self, run_id):
        from ..core.scheduled_moves import release_scheduled_run

        try:
            release_scheduled_run(run_id)
        except (OSError, ValueError) as exc:
            self._log(f"⚠️ Verschiebeplan konnte nicht freigegeben werden: {exc}", "warn")
