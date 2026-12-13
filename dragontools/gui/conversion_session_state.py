# -*- coding: utf-8 -*-
"""
dragontools/gui/conversion_session_state.py

Zentraler Laufzeitzustand einer Konvertierungs-Session.
Alle transienten Zustandsfelder, die früher direkt auf ConvertWidget lagen,
sind hier gebündelt. Keine PyQt6-Abhängigkeiten.
"""
from __future__ import annotations

from ..core.conversion_artifacts import ConversionArtifactBundle
from ..core.path_syntax import path_compare_key


class ConversionSessionState:
    """
    Kapselt den gesamten veränderlichen Zustand eines Konvertierungs-Laufs.

    Instanz wird einmalig in ConvertWidget erzeugt und per Dependency
    Injection an alle Controller weitergereicht.  Controller lesen und
    schreiben den State ausschließlich über diese Klasse – kein Zugriff
    über »owner«.
    """

    def __init__(self) -> None:
        self.watch_intake_blocked = False
        # ── Per-Datei-Metadaten ─────────────────────────────────────
        self.file_overrides: dict[str, dict] = {}
        """Override-Einstellungen pro Eingabepfad  (path → override_dict)."""

        self.planned_targets: dict[str, object] = {}
        """Geplante Zielverzeichnisse für Verschieben  (path → target)."""

        self.restored_move_context: dict[str, object] = {}
        """Aus Move-Journal wiederhergestellter Kontext bis zum nächsten Move-Only-Lauf."""

        # ── Run-weite Zähler / Flags ────────────────────────────────
        self.fertig: set[str] = set()
        """Ausgabepfade erfolgreich abgeschlossener Dateien."""

        self.sidecar_outputs_by_video: dict[str, list[str]] = {}
        """Externe Begleitdateien (Subs) pro Videodatei  (output_path → [sidecar, …]).
        Wird von conversion_result_service befüllt, sobald ein Worker ✅ meldet.
        Leere Liste = Datei fertig, aber keine externen Subs erzeugt.
        """

        self.artifacts_by_input: dict[str, ConversionArtifactBundle] = {}
        """Atomare Worker-Ergebnis-Snapshots pro Eingabedatei."""

        self.pending_postprocess_inputs: set[str] = set()
        """Eingabepfade, deren NFO-/Trickplay-Nacharbeit noch nicht terminal gemeldet wurde."""

        self.finish_waiting_for_postprocess: bool = False
        """True, wenn der Worker fertig ist, die GUI aber noch Postprocessing-Ergebnisse abwartet."""

        self.preflight_rows_by_path: dict[str, dict] = {}
        """Zuletzt bekannte Preflight-/Regelvorschau pro Eingabepfad."""

        self.completed_inputs: set[str] = set()
        """Eingabepfade, die der Worker abgearbeitet hat (OK + Fehler)."""

        self.run_results: dict[str, dict] = {}
        """Terminale Ergebniszeilen des aktuellen Laufs (input_path -> Ergebnisdaten)."""

        self.move_report_log: list = []
        """Kumulierter Verschiebebericht für Zwischenverschiebungen."""

        self.move_ok_count: int = 0
        """Kumulierte Anzahl erfolgreich verschobener Videodateien."""

        self.move_error_count: int = 0
        """Kumulierte Anzahl fehlgeschlagener Verschiebeversuche."""

        self.pending_remove_paths: set[str] = set()
        """Pfade, die nach Worker-Abschluss aus der Liste entfernt werden."""

        self.total_files: int = 0
        """Gesamtzahl Dateien im aktuellen Run."""

        self.last_total_pct: int = 0
        """Letzter Gesamt-Prozentwert (verhindert Rücksprünge)."""

        self.active_file_progress: dict[str, int] = {}
        """Aktuelle Datei-Fortschritte im Parallelbetrieb  (input_path -> Prozent)."""

        self.active_file_eta: dict[str, object] = {}
        self.active_file_phases = {}
        """Aktuelle ETA-Werte im Parallelbetrieb  (input_path -> Sekunden/None)."""

        self.progress_focus_path: str | None = None
        """Optional fokussierte Datei für die Fortschrittsanzeige; None = aktive gesamt."""

        self.current_log_path: str | None = None
        """Pfad zur aktiven Log-Datei des laufenden Workers."""

        self.job_journal = None
        self.job_report_run_id = ""
        self.scheduled_move_run: dict | None = None
        self.scheduled_move_run_by_output: dict[str, dict | None] = {}
        self.move_log_context: dict = {}
        """Aktives Job-Journal des aktuellen Laufs (oder None)."""

        self.restored_job_journal_path: str = ""
        """Durables Vorgänger-Journal einer geladenen Restqueue bis zum erfolgreichen Neustart."""

        self.job_journal_current_path: str | None = None
        """Zuletzt im Journal als laufend markierte Datei."""

        self.job_journal_current_paths: set[str] = set()
        """Alle im Journal aktuell als laufend markierten Dateien."""

        self.summary_written: bool = False
        """Schutz-Flag – verhindert doppeltes Schreiben der Run-Zusammenfassung."""

        self.finalization_in_progress: bool = False
        """Reentrancy-Guard für genau einen terminalen Run-Finalizer."""

        self.start_reserved: bool = False
        """Synchroner Start-Lock gegen Doppelstarts vor ``QThread.isRunning()``.

        Wird bereits vor Preflight/Worker-Erzeugung gesetzt und erst beim terminalen
        Run-Ende oder bei einem fehlgeschlagenen Start wieder freigegeben.
        """

        # ── Worker-Referenzen ───────────────────────────────────────
        self.thread = None
        """Aktiver ConverterThread oder DVRemuxThread (oder None)."""

        self.move_thread = None
        """Aktiver MoveThread (oder None)."""

        self.retired_move_threads: list = []
        """Fertig gelaufene MoveThreads, die noch kurz referenziert bleiben."""

        self.incremental_move_active: bool = False
        """True während 'Fertige verschieben' parallel zu einem laufenden Encode."""

        self.waiting_for_scheduled_move = False

    @property
    def postprocess_outputs_by_input(self) -> dict[str, list[dict]]:
        """Read-only compatibility snapshot derived from canonical bundles.

        v10 made ``artifacts_by_input`` the single source of truth.  Keeping a
        second mutable postprocess map made stale state possible after moves.
        """
        return {
            input_path: [dict(item) for item in bundle.postprocess]
            for input_path, bundle in self.artifacts_by_input.items()
        }

    def consume_moved_output(self, output_path: str) -> list[str]:
        """Consume move-only state after a successfully moved video."""
        output = str(output_path or "")
        self.fertig.discard(output)
        self.sidecar_outputs_by_video.pop(output, None)
        self.planned_targets.pop(output, None)
        consumed: list[str] = []
        for input_path, bundle in list(self.artifacts_by_input.items()):
            if str(bundle.output_path or "") == output:
                consumed.append(input_path)
                self.artifacts_by_input.pop(input_path, None)
        return consumed

    def sidecars_for_move(self) -> dict[str, list[str]]:
        """Build the move companion map from canonical terminal bundles.

        Journal/recovery entries in ``sidecar_outputs_by_video`` are preserved;
        fresh conversion bundles override them for their concrete output path.
        """
        result = {key: list(value or []) for key, value in self.sidecar_outputs_by_video.items()}
        for bundle in self.artifacts_by_input.values():
            if bundle.output_path and bundle.status == "✅":
                result[bundle.output_path] = list(bundle.sidecars)
        return result

    # ── Lifecycle ───────────────────────────────────────────────────

    def reset_file_for_requeue(self, path: str) -> None:
        """Clear the previous attempt while preserving newly prepared options."""
        key = path_compare_key(path)
        outputs = {path}
        for input_path, bundle in list(self.artifacts_by_input.items()):
            if path_compare_key(input_path) == key:
                if bundle.output_path:
                    outputs.add(bundle.output_path)
                self.artifacts_by_input.pop(input_path, None)
        for values in (self.completed_inputs, self.pending_remove_paths, self.pending_postprocess_inputs):
            values.difference_update(p for p in list(values) if path_compare_key(p) == key)
        for mapping in (self.run_results, self.active_file_progress, self.active_file_eta, self.active_file_phases):
            for p in list(mapping):
                if path_compare_key(p) == key:
                    if mapping is self.run_results and mapping[p].get("output_path"):
                        outputs.add(mapping[p]["output_path"])
                    mapping.pop(p, None)
        output_keys = {path_compare_key(p) for p in outputs}
        self.fertig.difference_update(p for p in list(self.fertig) if path_compare_key(p) in output_keys)
        for p in list(self.sidecar_outputs_by_video):
            if path_compare_key(p) in output_keys:
                self.sidecar_outputs_by_video.pop(p, None)
        if self.progress_focus_path and path_compare_key(self.progress_focus_path) == key:
            self.progress_focus_path = None

    def release_file_analysis(self, path: str) -> None:
        """Drop transient lists as soon as a file reaches a terminal result."""
        self.preflight_rows_by_path.pop(path, None)
        self.active_file_progress.pop(path, None)
        self.active_file_eta.pop(path, None)
        self.active_file_phases.pop(path, None)
        if self.progress_focus_path == path:
            self.progress_focus_path = None

    def reset_for_run(self, file_count: int) -> None:
        """Setzt den Laufzeitzustand für einen neuen Conversion-Run zurück."""
        self.fertig.clear()
        self.sidecar_outputs_by_video.clear()
        self.completed_inputs.clear()
        self.run_results.clear()
        self.move_report_log.clear()
        self.artifacts_by_input.clear()
        self.pending_postprocess_inputs.clear()
        self.finish_waiting_for_postprocess = False
        self.preflight_rows_by_path.clear()
        self.move_ok_count = 0
        self.move_error_count = 0
        self.pending_remove_paths.clear()
        self.current_log_path = None
        self.job_journal = None
        self.job_report_run_id = ""
        self.scheduled_move_run = None
        self.scheduled_move_run_by_output.clear()
        self.job_journal_current_path = None
        self.job_journal_current_paths.clear()
        self.total_files = file_count
        self.summary_written = False
        self.finalization_in_progress = False
        self.last_total_pct = 0
        self.incremental_move_active = False
        self.waiting_for_scheduled_move = False
        self.retired_move_threads.clear()
        self.active_file_progress.clear()
        self.active_file_eta.clear()
        self.active_file_phases.clear()
        self.progress_focus_path = None

    def clear_all(self) -> None:
        """Vollständiges Reset – inkl. Overrides, Targets und Run-Zustand."""
        self.file_overrides.clear()
        self.preflight_rows_by_path.clear()
        self.planned_targets.clear()
        self.restored_move_context.clear()
        self.fertig.clear()
        self.sidecar_outputs_by_video.clear()
        self.completed_inputs.clear()
        self.run_results.clear()
        self.move_report_log.clear()
        self.artifacts_by_input.clear()
        self.pending_postprocess_inputs.clear()
        self.finish_waiting_for_postprocess = False
        self.move_ok_count = 0
        self.move_error_count = 0
        self.pending_remove_paths.clear()
        self.total_files = 0
        self.last_total_pct = 0
        self.active_file_progress.clear()
        self.active_file_eta.clear()
        self.active_file_phases.clear()
        self.progress_focus_path = None
        self.current_log_path = None
        self.job_journal = None
        self.job_report_run_id = ""
        self.scheduled_move_run = None
        self.scheduled_move_run_by_output.clear()
        self.job_journal_current_path = None
        self.job_journal_current_paths.clear()
        self.restored_job_journal_path = ""
        # A clear callback can run while the finalizer owns this guard.
        self.summary_written = self.finalization_in_progress
        self.start_reserved = False
        self.thread = None
        self.move_thread = None
        self.retired_move_threads.clear()
        self.incremental_move_active = False
        self.waiting_for_scheduled_move = False
