# -*- coding: utf-8 -*-
"""Start-Workflows für Convert, Move-Only und DV-Remux."""
from __future__ import annotations

import traceback
from dataclasses import replace
from typing import Callable

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QMessageBox

from ..core.disk_space import check_conversion_disk_space, format_disk_space_issues
from ..core.file_override_normalization import is_move_only
from ..core.parallel_settings import parallel_jobs_for_encoder
from ..core.path_syntax import path_compare_key
from ..core.settings_app import APP_NAME, APP_ORG


class ConversionStartCoordinator:
    """Orchestriert ausschließlich den Start neuer Runs.

    Worker-Erzeugung, Worker-Lifecycle und Fortschrittsdarstellung liegen in
    separaten Services und werden hier nur zusammengesetzt.
    """

    def __init__(
        self,
        *,
        state,
        ui,
        log: Callable,
        collect_encoder_options: Callable[[], dict],
        get_target_paths: Callable[[], dict[str, str]],
        refresh_queue: Callable[[], None],
        set_start_enabled: Callable[[bool], None],
        set_queue_edit: Callable[[bool], None],
        preflight,
        worker_factory,
        lifecycle,
        progress_presenter,
        qt_parent,
    ) -> None:
        self._state = state
        self._ui = ui
        self._log = log
        self._collect_encoder_options = collect_encoder_options
        self._get_target_paths = get_target_paths
        self._refresh_queue = refresh_queue
        self._set_start_enabled = set_start_enabled
        self._set_queue_edit = set_queue_edit
        self._preflight = preflight
        self._worker_factory = worker_factory
        self._lifecycle = lifecycle
        self._progress = progress_presenter
        self._qt_parent = qt_parent

    def get_start_files(self) -> list[str]:
        files = self._ui.file_list.get_paths()
        if not files:
            QMessageBox.warning(self._qt_parent, "Keine Dateien", "Bitte zuerst Dateien hinzufügen.")
            return []
        return files

    def start_convert(self) -> None:
        if not self._claim_start():
            return
        launched = False
        try:
            files = self.get_start_files()
            if not files or not self._preflight.run_if_needed(files):
                return

            self._progress.reset(len(files))
            encoder_options = self._collect_encoder_options()
            settings = getattr(self._qt_parent, "settings", None) or QSettings(APP_ORG, APP_NAME)
            parallel_jobs = parallel_jobs_for_encoder(
                settings,
                str(encoder_options.get("encoder", "cpu")),
            )
            if not self.confirm_disk_space(files, parallel_jobs):
                return
            worker = self._worker_factory.create_converter(
                files,
                encoder_options=encoder_options,
                parallel_jobs=parallel_jobs,
            )
            self._state.thread = worker
            self._lifecycle.connect_worker_signals(
                worker,
                total_progress_slot=self._progress.on_total_progress,
            )
            self._ui.pause_btn.setEnabled(True)
            launch_result = self._lifecycle.start_worker_ui_state(
                worker,
                f"▶ Starte {len(files)} Datei(en) ...",
                mode="convert",
                files=files,
            )
            launched = launch_result is not False
            if not launched:
                self._state.thread = None
        except Exception:
            self._log("❌ Unbehandelte Ausnahme in start_convert()", "error")
            self._log(traceback.format_exc(), "error")
        finally:
            if not launched:
                # Any exception after worker assignment (for example a broken
                # Qt signal wrapper) must not leave a stale unstarted worker.
                self._state.thread = None
                self._release_start_claim()

    def start_move_only(self, selected_paths=None) -> None:
        if not self._claim_start():
            return
        launched = False
        try:
            selective = selected_paths is not None
            files = self.get_start_files()
            if selective:
                selected = {path_compare_key(path) for path in selected_paths}
                files = [path for path in files if path_compare_key(path) in selected]
            if not files:
                return

            run_results = getattr(self._state, "run_results", {})
            ready_results = {
                path: row for path in files
                if (row := run_results.get(path))
                and row.get("output_path") in self._state.fertig
            }
            files = list(dict.fromkeys(ready_results.get(path, {}).get("output_path", path) for path in files))

            paths = self._get_target_paths()
            preserved_sidecars = dict(self._state.sidecar_outputs_by_video)
            retained_results = dict(run_results) if selective else ready_results
            retained_finished = set(self._state.fertig) if selective else set()
            retained_artifacts = dict(self._state.artifacts_by_input) if selective else {}

            # Move-Only starts with arbitrary existing media, not conversion
            # artifacts. Discover already-present subtitle/NFO/trickplay
            # companions so MoveThread can stage and move them transactionally.
            from ..core.move_companion_discovery import merge_discovered_move_companions
            preserved_sidecars = merge_discovered_move_companions(files, preserved_sidecars)
            for key, bundle in retained_artifacts.items():
                if bundle.status == "✅" and bundle.output_path in files:
                    # The canonical bundle must include newly found companions;
                    # otherwise it overwrites discovery when the move map is built.
                    retained_artifacts[key] = replace(
                        bundle, sidecars=tuple(preserved_sidecars.get(bundle.output_path, ())),
                    )

            target_plan = self._prepare_move_only_targets(files, paths, selective=selective)
            if target_plan is None:
                return
            preserved_planned_targets, restore_context = target_plan

            self._progress.reset(len(files))
            # reset_for_run intentionally preserves start_reserved; restore the
            # move-specific state gathered before the reset.
            self._state.planned_targets.update(preserved_planned_targets)
            self._state.sidecar_outputs_by_video.update(preserved_sidecars)
            if not selective:
                self._state.restored_move_context.update(restore_context)
            if retained_results:
                self._state.run_results.update(retained_results)
            if retained_artifacts:
                self._state.artifacts_by_input.update(retained_artifacts)
            self._state.fertig.update(retained_finished, files)

            self._log(f"🚚 Move-Only: Verschiebe {len(files)} Datei(en) …")
            self._set_start_enabled(False)
            self._set_queue_edit(False)
            self._ui.abort_btn.setEnabled(True)
            self._ui.pause_btn.setEnabled(False)
            self._ui.pause_btn.setText("⏸ Pause")
            self._refresh_queue()
            if selective:
                launch_result = self._preflight.start_move(
                    files, None, keep_move_queue=True,
                    move_context=dict(restore_context, target_paths=paths),
                )
            else:
                launch_result = self._preflight.start_move(files, None)
            launched = launch_result is not False
        except Exception:
            self._log("❌ Unbehandelte Ausnahme in start_move_only()", "error")
            self._log(traceback.format_exc(), "error")
        finally:
            if not launched:
                self._set_start_enabled(True)
                self._set_queue_edit(True)
                self._ui.abort_btn.setEnabled(False)
                self._ui.pause_btn.setEnabled(False)
                self._ui.pause_btn.setText("⏸ Pause")
                self._release_start_claim()
                self._refresh_queue()

    def _prepare_move_only_targets(self, files, paths, *, selective):
        from PyQt6.QtWidgets import QDialog
        from .preflight_dialog import PreFlightDialog

        planned_targets = dict(self._state.planned_targets)
        restore_context = dict(getattr(self._state, "restored_move_context", {}) or {})
        if restore_context and all(str(path) in planned_targets for path in files):
            restored_paths = restore_context.get("target_paths")
            if isinstance(restored_paths, dict):
                for key in ("tv", "anime", "film"):
                    value = str(restored_paths.get(key) or "")
                    if value:
                        paths[key] = value
            self._log("🚚 Move-Only: gespeicherte Ziele aus Move-Journal werden verwendet.", "info")
            return planned_targets, restore_context

        dialog = PreFlightDialog(
            files,
            tv_path=paths.get("tv") or None,
            anime_path=paths.get("anime") or None,
            filme_path=paths.get("film") or None,
            parent=self._qt_parent,
        )
        dialog.setWindowTitle("Zielordner festlegen – Move-Only")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None

        planned = dialog.get_planned_targets()
        if selective:
            planned_targets.update(planned)
        else:
            self._state.planned_targets = planned_targets = dict(planned)
            self._state.restored_move_context.clear()
        if dialog.should_save_report():
            self._preflight.save_report(files, planned_targets, paths, title="Preflight-Bericht - Move-Only")
        return planned_targets, {}

    def start_dv_remux(self) -> None:
        if not self._claim_start():
            return
        launched = False
        try:
            files = self.get_start_files()
            if not files:
                return

            self._progress.reset(len(files))
            thread = self._worker_factory.create_dv_remux(files)
            self._state.thread = thread
            self._lifecycle.connect_worker_signals(
                thread,
                total_progress_slot=self._ui.progress_bar.setValue,
            )
            self._ui.pause_btn.setEnabled(False)
            self._ui.pause_btn.setText("⏸ Pause")
            launch_result = self._lifecycle.start_worker_ui_state(
                thread,
                f"📦 DV-Remux startet für {len(files)} Datei(en) ...",
                mode="dv_remux",
                files=files,
            )
            launched = launch_result is not False
            if not launched:
                self._state.thread = None
        except Exception:
            self._log("❌ Unbehandelte Ausnahme in start_dv_remux()", "error")
            self._log(traceback.format_exc(), "error")
        finally:
            if not launched:
                self._state.thread = None
                self._release_start_claim()

    def _claim_start(self) -> bool:
        """Atomarer GUI-seitiger Start-Lock.

        ``QThread.start()`` und ``QThread.isRunning()`` sind nicht als synchroner
        Doppelstart-Schutz geeignet: zwischen beiden Zuständen kann ein zweites
        Click-/Auto-Start-Ereignis eintreffen.
        """
        if bool(getattr(self._state, "start_reserved", False)) or bool(getattr(self._state, "finalization_in_progress", False)):
            self._log("Start bereits vorgemerkt; doppelter Start wurde blockiert.", "warn")
            return False
        if self._lifecycle.active_worker():
            self._log("Start während laufender Verarbeitung oder Verschieben gesperrt.", "warn")
            return False
        self._state.start_reserved = True
        return True

    def _release_start_claim(self) -> None:
        self._state.start_reserved = False

    def confirm_disk_space(self, files: list[str], parallel_jobs: int) -> bool:
        overrides = getattr(self._state, "file_overrides", {})
        files = [path for path in files if not is_move_only(overrides.get(path))]
        if not files:
            return True
        try:
            result = check_conversion_disk_space(
                files,
                parallel_jobs=parallel_jobs,
                overwrite_original=bool(self._ui.over_cb.isChecked()),
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._log(f"Speicherplatzprüfung konnte nicht ausgeführt werden: {exc}", "warn")
            return True

        if not result.issues:
            return True

        text = format_disk_space_issues(result)
        for line in text.splitlines():
            self._log(line, "warn")

        if result.has_critical:
            QMessageBox.critical(self._qt_parent, "Zu wenig Speicherplatz", text)
            return False

        answer = QMessageBox.question(
            self._qt_parent,
            "Speicherplatz knapp",
            text + "\n\nTrotzdem starten?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
