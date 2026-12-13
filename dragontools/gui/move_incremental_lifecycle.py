# -*- coding: utf-8 -*-
from __future__ import annotations

import traceback
from pathlib import Path

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QMessageBox

from ..core.callback_dispatch import invoke_callback
from ..worker.log_dispatch import dispatch_log
from .move_lifecycle_helpers import claim_move_finish, owned_move_callback
from ..core.move_source_probe import probe_companions, probe_move_source
from ..core.move_log_naming import early_move_log_context
from ..core.settings_app import APP_NAME, APP_ORG
from ..core.settings_storage import (
    DEFAULT_EPISODE_REPLACEMENT_MODE,
    SET_KEY_EPISODE_REPLACEMENT_MODE,
    SET_KEY_MOVE_CONFLICT,
)
from .jellyfin_refresh_dispatch import dispatch_after_move
from .conversion_scheduled_storage import conversion_move_targets
from .move_lifecycle_helpers import (
    remove_moved_queue_row,
    retire_move_thread,
    successful_video_sources,
)


class IncrementalMoveLifecycle:
    """Zwischenverschieben bereits fertiger Outputs während eines laufenden Runs."""

    def __init__(
        self,
        *,
        state,
        ui,
        log,
        parent,
        get_target_paths,
        set_start_enabled,
        set_queue_edit,
        refresh_queue,
        worker_factory,
        on_move_req,
        on_finished=None,
    ) -> None:
        self._state = state
        self._ui = ui
        self._log = lambda message, level='info': dispatch_log(log, message, level)
        self._parent = parent
        self._get_target_paths = get_target_paths
        self._set_start_enabled = set_start_enabled
        self._set_queue_edit = set_queue_edit
        self._refresh_queue = refresh_queue
        self._worker_factory = worker_factory
        self._on_move_req = on_move_req
        self._on_finished = on_finished

    def prompt_and_start(self) -> None:
        try:
            if self._state.move_thread and self._state.move_thread.isRunning():
                QMessageBox.information(self._parent, "Verschieben läuft", "Es läuft bereits ein Verschiebevorgang.")
                return

            files = self.collect_candidates()
            if not files:
                QMessageBox.information(
                    self._parent,
                    "Keine fertigen Dateien",
                    "Aktuell gibt es keine erfolgreich konvertierten Dateien, die verschoben werden können.",
                )
                self._refresh_queue()
                return

            reply = QMessageBox.question(
                self._parent,
                "Fertige Dateien verschieben?",
                f"Es werden {len(files)} bereits erfolgreich konvertierte Datei(en) verschoben.\n\n"
                "Die aktuell laufende Datei wird nicht berührt.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.start(files, allow_stopped=True)
        except Exception:
            self._log("❌ Unbehandelte Ausnahme in move_finished_now()", "error")
            self._log(traceback.format_exc(), "error")

    def collect_candidates(self) -> list[str]:
        files: list[str] = []
        sidecars = self._state.sidecars_for_move()
        for path in sorted(self._state.fertig):
            if not path:
                continue
            probe = probe_move_source(path)
            if probe.available:
                files.append(path)
                continue
            self._log_unavailable_candidate(path, probe, sidecars.get(path, []))
        return files

    def _log_unavailable_candidate(self, path: str, probe, companions: list[str]) -> None:
        planned = self._state.planned_targets.get(path)
        companion_status = probe_companions(companions)
        parent_text = (
            "ja" if probe.parent_available is True
            else "nein" if probe.parent_available is False
            else "unbekannt"
        )
        lines = [
            f"⚠️ Fertige Datei aktuell nicht erreichbar – bleibt für späteres Verschieben vorgemerkt: {Path(path).name}",
            f"   Quelle: {path}",
            "   Quelle erreichbar: nein",
            f"   Prüfung: {probe.attempts} Versuch(e), letzter Fehler: {probe.error_text or 'unbekannt'}",
            f"   Elternordner erreichbar: {parent_text}",
            f"   Dateigröße: {probe.size_bytes if probe.size_bytes is not None else 'unbekannt'}",
            f"   Geplantes Ziel: {planned if planned else 'nicht gesetzt'}",
            f"   Companion-Dateien: {len(companion_status)}",
        ]
        if probe.parent_error_text:
            lines.append(f"   Elternordner-Fehler: {probe.parent_error_text}")
        for companion, available, error in companion_status:
            marker = "✅" if available else "⚠️"
            suffix = "" if available else f" ({error})"
            lines.append(f"      {marker} {companion}{suffix}")
        self._log("\n".join(lines), "warn")

    def start(self, files: list[str], *, allow_stopped: bool = False, after_conversion: bool = False) -> bool:
        if not files or self._state.move_thread is not None:
            return False
        conversion = self._state.thread
        conversion_running = bool(conversion and conversion.isRunning())
        if not conversion_running and not (allow_stopped or after_conversion):
            self._refresh_queue()
            return False
        try:
            self._start_owned(files, early=allow_stopped)
            if not conversion_running:
                self._set_start_enabled(False)
            return True
        except Exception:
            worker = self._state.move_thread
            self._state.move_thread = None
            self._state.incremental_move_active = False
            retire_move_thread(self._state, worker)
            self._ui.move_finished_btn.setEnabled(True)
            self._refresh_queue()
            self._log(traceback.format_exc(), 'error')
            return False

    def _start_owned(self, files: list[str], *, early: bool = False) -> None:
        state = self._state
        ui = self._ui
        conversion_thread = state.thread
        paths = self._get_target_paths()
        settings = QSettings(APP_ORG, APP_NAME)
        conflict_mode = settings.value(SET_KEY_MOVE_CONFLICT, "skip", type=str)
        episode_replacement_mode = settings.value(
            SET_KEY_EPISODE_REPLACEMENT_MODE,
            DEFAULT_EPISODE_REPLACEMENT_MODE,
            type=str,
        )
        log_file_path = getattr(conversion_thread, "log_file_path", None) or state.current_log_path or None
        state.incremental_move_active = True
        self._log(f"📦 Zwischenverschieben: {len(files)} fertige Datei(en) …", "info")
        move_thread = self._worker_factory(
            files,
            tv_path=paths.get("tv") or None,
            anime_path=paths.get("anime") or None,
            filme_path=paths.get("film") or None,
            shutdown_getter=lambda: False,
            planned_targets=conversion_move_targets(state, files),
            all_video_files=list(getattr(ui.file_list, "get_paths", lambda: [])()),
            conflict_mode=conflict_mode,
            episode_replacement_mode=episode_replacement_mode,
            log_file_path=log_file_path,
            move_log_context=early_move_log_context() if early else getattr(state, "move_log_context", {}),
            sidecar_outputs_by_video=state.sidecars_for_move(),
        )
        state.move_thread = move_thread
        move_thread.log_line.connect(lambda message: invoke_callback(self._log, message))
        move_thread.request_user.connect(
            lambda request_id, payload: owned_move_callback(state, move_thread,
                self._on_move_req, request_id, dict(payload, _request_worker=move_thread))
        )
        move_thread.file_counted.connect(
            lambda done, total: self._log(f"📦 Zwischenverschieben: {done}/{total}", "info")
        )
        if hasattr(move_thread, "file_moved"):
            move_thread.file_moved.connect(
                lambda path: owned_move_callback(state, move_thread, self._remove_queue_row, path)
            )
        ui.move_finished_btn.setEnabled(False)
        self._refresh_queue()
        result_signal = getattr(move_thread, "batch_finished", None) or move_thread.finished
        result_signal.connect(lambda *_args, thread=move_thread: self.finish(thread))
        move_thread.start()
        ui.abort_btn.setEnabled(True)

    def finish(self, move_thread=None) -> None:
        move_thread = move_thread or self._state.move_thread
        if not claim_move_finish(move_thread):
            return
        owns_ui = self._state.move_thread is move_thread
        try:
            state = self._state
            ui = self._ui
            move_thread = move_thread or state.move_thread
            move_log = list(getattr(move_thread, "_move_report_log", []) or [])
            move_ok = int(getattr(move_thread, "ok_count", 0) or 0)
            move_errors = int(getattr(move_thread, "error_count", 0) or 0)

            state.move_report_log.extend(move_log)
            state.move_ok_count += move_ok
            state.move_error_count += move_errors
            if not hasattr(move_thread, "file_moved"):
                for path in successful_video_sources(move_log):
                    self._remove_queue_row(path)
            if move_ok:
                dispatch_after_move(move_log, self._log)

            if not owns_ui:
                retire_move_thread(state, move_thread)
                return
            state.incremental_move_active = False
            if state.move_thread is move_thread:
                state.move_thread = None
            retire_move_thread(state, move_thread)
            if getattr(move_thread, "abort_requested", False):
                self._log(f"Zwischenverschieben abgebrochen. {move_ok} Datei(en) verschoben.", "warn")
            else:
                self._log_finish(move_ok, move_errors)

            conversion_running = bool(state.thread and state.thread.isRunning())
            self._set_queue_edit(True)
            self._set_start_enabled(not conversion_running and not getattr(state, "start_reserved", False))
            if not conversion_running:
                ui.abort_btn.setEnabled(False)
                ui.pause_btn.setEnabled(False)
                ui.pause_btn.setText("⏸ Pause")
            self._refresh_queue()
        except Exception:
            if owns_ui:
                self._state.incremental_move_active = False
            if self._state.move_thread is move_thread:
                self._state.move_thread = None
            retire_move_thread(self._state, move_thread)
            self._log("❌ Unbehandelte Ausnahme in _finish_incremental_move()", "error")
            self._log(traceback.format_exc(), "error")
            self._refresh_queue()
        finally:
            if owns_ui and self._on_finished is not None:
                self._on_finished()

    def _remove_queue_row(self, path: str) -> None:
        remove_moved_queue_row(self._state, self._ui.file_list, path)
        self._refresh_queue()

    def _log_finish(self, move_ok: int, move_errors: int) -> None:
        if move_errors:
            self._log(f"⚠️ Zwischenverschieben abgeschlossen: {move_ok} OK / {move_errors} Fehler.", "warn")
        else:
            self._log(f"✅ Zwischenverschieben abgeschlossen: {move_ok} Datei(en) verschoben.", "info")
