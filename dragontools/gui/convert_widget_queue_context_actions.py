# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMenu, QMessageBox

from .media_info_dialog import MediaInfoDialog
from .playback_diagnostics import show_playback_test
from .file_worker_pause import add_file_worker_pause_action
from ..core.models import normalize_override_dict
from ..core.file_override_normalization import effective_strip_only, is_move_only
from ..core.encoder_profile_override import effective_encoder_settings, file_override_may_enable_encoder_option
from ..core.path_syntax import display_name
from ..rules.move_rules import planned_target_dir


class ConvertWidgetQueueContextActionsMixin:

    def _ctx_menu(self, pos) -> None:
        item = self._ui.file_list.itemAt(pos)
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("\U0001F6C8 Medieninfo", lambda: self._show_media_info(path))
        menu.addAction("\U0001F9EA Regel-/Profil-Simulator", lambda: self._show_rule_test(path))
        selected_paths = self._context_selected_paths(path)
        add_file_worker_pause_action(menu, path,
            worker_provider=self._controller.active_worker,
            refresh=self._refresh_queue_window, log=self._log, source_list=self._ui.file_list)
        if self._controller.is_file_active(path):
            menu.addSeparator()
            menu.addAction(
                "⏹ FFmpeg für diese laufende Datei beenden",
                lambda: self._terminate_current_ffmpeg_for_path(path),
            )
        menu.addSeparator()
        target_label = (
            f"📁 Zielordner für Auswahl ({len(selected_paths)}) ändern …"
            if len(selected_paths) > 1
            else "📁 Zielordner ändern …"
        )
        menu.addAction(
            target_label,
            lambda paths=tuple(selected_paths): self._change_planned_target(paths),
        )
        if self._is_queue_blocking_move_active():
            menu.exec(self._ui.file_list.mapToGlobal(pos))
            return
        menu.addSeparator()
        move_label = f"🚚 Nur verschieben für Auswahl ({len(selected_paths)})" if len(selected_paths) > 1 else "🚚 Nur verschieben"
        move_action = menu.addAction(move_label, lambda paths=tuple(selected_paths): self._toggle_move_only(paths))
        move_action.setCheckable(True)
        move_action.setChecked(all(is_move_only(self._state.file_overrides.get(path)) for path in selected_paths))
        move_action.setToolTip("Nach Warteschlangenreihenfolge ohne Konvertierung zum Verschieben bereitstellen.")
        if self._ui.move_only_btn.isEnabled():
            menu.addAction("🚚 Auswahl jetzt verschieben …", lambda paths=tuple(selected_paths): self._start_move_only(paths))
        strip_selected = all(
            normalize_override_dict(self._state.file_overrides.get(selected, {})).get("processing_mode") == "strip_only"
            for selected in selected_paths
        )
        strip_label = f"🧹 Strip-Only für Auswahl ({len(selected_paths)}) AN/AUS" if len(selected_paths) > 1 else "🧹 Strip-Only AN/AUS"
        strip_action = menu.addAction(strip_label, lambda paths=tuple(selected_paths): self._toggle_strip_only(paths))
        strip_action.setCheckable(True)
        strip_action.setChecked(strip_selected)
        menu.addAction(f"⚙️ Datei-Einstellungen für Auswahl ({len(selected_paths)}) …" if len(selected_paths) > 1 else "⚙️ Datei-Einstellungen …", lambda paths=tuple(selected_paths): self._edit_override(paths))
        encoder_label = (
            f"🎛️ Encoder / Skalierung für Auswahl ({len(selected_paths)}) …"
            if len(selected_paths) > 1
            else "🎛️ Encoder / Skalierung …"
        )
        menu.addAction(
            encoder_label,
            lambda paths=tuple(selected_paths): self._override_dialog.edit_encoder_override(paths),
        )
        menu.addAction("🏷 Encoder-Profil …", lambda: self._assign_encoder_profile(path))
        menu.addAction("\U0001F3AC IMAX AN/AUS", lambda: self._toggle_imax(path))
        menu.addAction("✂️ Auto-Crop-Vorschau …", lambda: self._show_autocrop_preview(path))
        review_dialog = getattr(self._state.thread, "_autocrop_review_dialog", None)
        if review_dialog is not None and review_dialog.rows:
            menu.addAction("✂️ Offene Auto-Crop-Freigaben …", review_dialog.show)
        menu.addAction("▶️ Kurzen Wiedergabetest erstellen …", lambda: show_playback_test(self, path))
        menu.addAction("\U0001F50E Quellbildprüfung ausführen", lambda: self._show_source_visual_check(path))
        menu.addAction("\u26a0\ufe0f Quellbildprüfung übergehen", lambda: self._allow_suspicious_source(path))
        menu.addAction("\u2796 Entfernen", lambda: self._remove_path(path))
        menu.exec(self._ui.file_list.mapToGlobal(pos))

    def _show_autocrop_preview(self, path):
        from .autocrop_preview_dialog import AutoCropPreviewDialog
        from .dialog_ownership import exec_owned_dialog

        override = dict(self._state.file_overrides.get(path) or {})
        if is_move_only(override) or effective_strip_only(self.strip_cb.isChecked(), override):
            QMessageBox.information(self, "Auto-Crop-Vorschau", "Bei diesem Auftrag bleibt das Video unverändert.")
            return
        defaults = self._rule_test_preview_options(probe_generator=False)
        options = effective_encoder_settings(
            default_codec=self.default_codec, default_crf=defaults["default_crf"], default_preset=defaults["default_preset"],
            default_scale_mode=defaults["default_scale_mode"], default_encoder_options=defaults["default_encoder_options"],
            file_override=override,
        )["encoder_options"]
        preview = AutoCropPreviewDialog(path, tools=self.tools, options=options, override=override, parent=self)
        self._autocrop_preview = preview
        try:
            preview.worker.start()
            exec_owned_dialog(preview)
        finally:
            self._autocrop_preview = None


    def _terminate_current_ffmpeg_for_path(self, path: str) -> None:
        if not self._controller.is_file_active(path):
            QMessageBox.information(
                self,
                "FFmpeg beenden",
                "Diese Datei wird aktuell nicht mehr verarbeitet.",
            )
            return
        reply = QMessageBox.question(
            self,
            "Aktuelles Encoding beenden",
            f"FFmpeg für '{Path(path).name}' wirklich beenden?\n\n"
            "Nur diese Datei wird abgebrochen. Die restliche Queue läuft weiter.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if self._controller.terminate_current_ffmpeg(path):
            self._log(f"⏹ Aktuelles Encoding beendet: {display_name(path)}", "warn")
        else:
            QMessageBox.information(
                self,
                "FFmpeg beenden",
                "Für diese Datei läuft gerade kein FFmpeg-Prozess mehr.",
            )
        self._refresh_queue_window()

    def _show_media_info(self, path: str) -> None:
        dlg = MediaInfoDialog(
            path,
            self,
            file_override=dict(self._state.file_overrides.get(path) or {}),
            planned_target=planned_target_dir(self._state.planned_targets.get(path)),
            subtitle_rules=self._get_subtitle_rules(),
            codec=self.default_codec,
            preview_options=self._rule_test_preview_options(),
        )
        dlg.exec()

    def rule_test_preview_options(self, *, probe_generator: bool = True) -> dict:
        """Provide the preview configuration through the widget's public API."""
        return self._rule_test_preview_options(probe_generator=probe_generator)

    def _rule_test_preview_options(self, *, probe_generator: bool = True) -> dict:
        from ..core.encoder_profile_override import SCALE_LABELS_TO_MODE
        from ..core.settings_access import settings_text
        from ..core.settings_conversion import (
            DEFAULT_OUTPUT_CONTAINER_DV,
            DEFAULT_OUTPUT_CONTAINER_STANDARD,
            SET_KEY_OUTPUT_CONTAINER_DV,
            SET_KEY_OUTPUT_CONTAINER_STANDARD,
        )

        scale_text = str(self.scale_combo.currentText() or "original")
        scale_mode = SCALE_LABELS_TO_MODE.get(scale_text, SCALE_LABELS_TO_MODE.get(scale_text.lower(), "original"))
        try:
            encoder_options = dict(self._enc_settings.collect_enc_opts() or {})
        except Exception:
            encoder_options = {}

        # Der Regel-/Preflight-Pfad muss dieselbe Generator-Capability sehen wie
        # der Worker. Ein per-Datei-Override darf den global ausgeschalteten
        # Generator aktivieren; deshalb wird bei irgendeinem aktiven Request der
        # gleiche --version-Vertrag wie beim Worker geprüft.
        generator_requested = probe_generator and (bool(encoder_options.get("hdr10plus_generator_enabled", False)) or any(
            normalize_override_dict(raw).get("generate_hdr10plus") is True
            or file_override_may_enable_encoder_option(raw, "hdr10plus_generator_enabled")
            for raw in dict(getattr(self._state, "file_overrides", {}) or {}).values()
        ))
        generator_available = False
        if generator_requested and probe_generator:
            try:
                from ..worker.hdr10plus_generator_client import (
                    HDR10PlusGeneratorClient,
                    generator_executable_available,
                )

                generator_path = str(getattr(self.tools, "hdr10plus_generator", "") or "")
                if generator_executable_available(generator_path):
                    probe = HDR10PlusGeneratorClient(
                        generator_path,
                        ffmpeg_path=getattr(self.tools, "ffmpeg", "ffmpeg"),
                        ffprobe_path=getattr(self.tools, "ffprobe", "ffprobe"),
                    ).probe_version()
                    generator_available = bool(probe.success and probe.version)
            except Exception as exc:
                self._log(
                    f"HDR10+-Generator konnte für Preflight nicht geprüft werden: {exc}",
                    "warn",
                )
        encoder_options["_hdr10plus_generator_available"] = generator_available
        return {
            "global_strip_only": self.strip_cb.isChecked(),
            "default_crf": int(self.crf_spin.value()),
            "default_preset": str(self.preset_combo.currentText() or "medium"),
            "default_scale_mode": scale_mode,
            "default_encoder_options": encoder_options,
            "autocrop_enabled": bool(self.autocrop_cb.isChecked()),
            "standard_container": settings_text(
                self.settings,
                SET_KEY_OUTPUT_CONTAINER_STANDARD,
                DEFAULT_OUTPUT_CONTAINER_STANDARD,
                allowed=("mkv", "mp4"),
            ),
            "dv_container": settings_text(
                self.settings,
                SET_KEY_OUTPUT_CONTAINER_DV,
                DEFAULT_OUTPUT_CONTAINER_DV,
                allowed=("mkv", "mp4"),
            ),
        }

    def _show_rule_test(self, path: str) -> None:
        self._rule_test.start(
            [path],
            title=f"Regel-/Profil-Simulator - {Path(path).name}",
            filesystem_checks=True,
        )

    def show_batch_rule_test(self, *, files_from_disk: bool = False) -> None:
        from PyQt6.QtWidgets import QFileDialog

        if files_from_disk:
            from ..core.path_syntax import is_video_file, normalize_user_path
            from .convert_widget_queue_add import VIDEO_FILE_DIALOG_PATTERNS

            selected, _ = QFileDialog.getOpenFileNames(
                self, "Mediendateien prüfen", "", f"Videodateien ({VIDEO_FILE_DIALOG_PATTERNS})",
            )
            files = [normalize_user_path(path) for path in selected if is_video_file(path)]
            if not files:
                return
        else:
            files = self.file_list.get_paths()
        if not files:
            QMessageBox.information(self, "Regel-/Profil-Simulator", "Die Warteschlange ist leer.")
            return

        self._rule_test.start(
            files,
            title=(f"Mediendateien prüfen ({len(files)})" if files_from_disk
                   else f"Regel-/Profil-Simulator - aktuelle Queue ({len(files)} Datei(en))"),
            filesystem_checks=not files_from_disk,
            enqueue_paths=self._file_queue.add_files if files_from_disk else None,
        )
