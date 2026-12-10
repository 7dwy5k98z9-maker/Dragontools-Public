# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Callable

from .hdr10plus_generator_client import hdr10plus_analysis_options
from .dv_command_runner import DVCommandRunner
from .dv_pipeline_context import DVPipelineState
from .frame_count_evidence import FrameCountEvidence
from .worker_events import HDR_MUX
from .dv_pipeline_timeouts import (
    timeout_dovi_editor as _TIMEOUT_DOVI_EDITOR,
    timeout_hevc_extract as _TIMEOUT_HEVC_EXTRACT,
    timeout_rpu_extract as _TIMEOUT_RPU_EXTRACT,
    timeout_rpu_inject as _TIMEOUT_RPU_INJECT,
)


def _report_mux(runner, path):
    report = getattr(runner, "report_file_phase", None)
    if callable(report):
        report(path, HDR_MUX)


class DVDynamicMetadataService:
    """Qt-freie DV/HDR10+-Metadatenstufen nach dem Video-Encode."""
    def __init__(
        self,
        *,
        tools,
        temp_state,
        audio_mux_service,
        rpu_service,
        hdr10plus_service,
        generator_client=None,
        encoder_options=None,
        level5_editor,
        failure_recovery,
        log: Callable[[str, str], None],
        verbose_log: Callable[[str], None],
        assert_nonempty_file: Callable[[Path, str], bool],
    ) -> None:
        self._tools = tools
        self._temp_state = temp_state
        self._audio_mux_service = audio_mux_service
        self._rpu_service = rpu_service
        self._hdr10plus_service = hdr10plus_service
        self._generator_client = generator_client
        self._analysis_options = hdr10plus_analysis_options(encoder_options)
        self._level5_editor = level5_editor
        self._failure_recovery = failure_recovery
        self._log = log
        self._vlog = verbose_log
        self._assert_nonempty_file = assert_nonempty_file
    def resolve_rpu_crop(
        self,
        state: DVPipelineState,
        runner: DVCommandRunner,
        *,
        save_crop_failure: Callable[..., Path],
    ) -> bool:
        req, files = state.request, state.files
        self._log("ℹ️  [DV][STEP 5/7] RPU-Crop / Level-5", "info")
        run_editor = runner.adapter(
            timeout=_TIMEOUT_DOVI_EDITOR(),
            label="STEP 5/7 dovi_tool editor",
        )
        state.rpu_to_use = self._level5_editor.resolve_rpu_for_crop(
            run_editor,
            crop=state.effective_crop,
            media_info=req.media_info,
            rpu_orig=files.rpu_orig,
            rpu_final=files.rpu_final,
            edit_json=files.edit_json,
            save_failure_artifacts=lambda level5_proc=None: save_crop_failure(
                state,
                runner,
                level5_proc=level5_proc,
            ),
        )
        if state.rpu_to_use is None:
            self._log(
                "❌ [DV][STEP 5/7] ERROR - RPU-Crop-Auflösung fehlgeschlagen - Abbruch.",
                "error",
            )
            return False
        return self._assert_nonempty_file(state.rpu_to_use, "STEP 6 RPU-Crop")
    def save_crop_failure(
        self,
        state: DVPipelineState,
        runner: DVCommandRunner,
        *,
        mux_plain_mp4_without_dv: Callable[[DVPipelineState, DVCommandRunner], bool],
        level5_proc=None,
    ) -> Path:
        req, files = state.request, state.files
        return self._failure_recovery.save_dv_crop_failure(
            input_path=req.input_path,
            output_path=req.output_path,
            crop=state.effective_crop,
            plain_mp4=files.plain_mp4,
            src_hevc=files.src_hevc,
            enc_hevc=files.enc_hevc,
            rpu_orig=files.rpu_orig,
            rpu_final=files.rpu_final,
            edit_json=files.edit_json,
            audio_tracks=state.audio_tracks,
            mux_plain_mp4_without_dv=lambda: mux_plain_mp4_without_dv(state, runner),
            level5_proc=level5_proc,
        )
    def mux_plain_mp4_without_dv(self, state: DVPipelineState, runner: DVCommandRunner) -> bool:
        req, files = state.request, state.files
        ok, tracks = self._audio_mux_service.mux_plain_mp4_without_dv(
            input_path=req.input_path,
            enc_mkv=None,
            audio_mux_src=files.audio_mux_src,
            enc_hevc=files.enc_hevc,
            plain_mp4=files.plain_mp4,
            audio_args=req.audio_args,
            audio_meta=state.audio_meta,
            audio_tracks=state.audio_tracks,
            tmp_dir=files.root,
            run_fn=runner.run,
        )
        state.audio_tracks = tracks
        return ok
    def inject_dynamic_metadata(
        self,
        state: DVPipelineState,
        runner: DVCommandRunner,
        *,
        validate_rpu_frame_parity: Callable[..., bool],
        verify_injected_rpu: Callable[..., bool],
    ) -> bool:
        req, files = state.request, state.files
        rpu_input_hevc = files.enc_hevc
        generate_hdr10plus = bool(getattr(req, "generate_hdr10plus", False))
        requires_hdr10plus = bool(
            getattr(req, "requires_hdr10plus", False)
            or getattr(req, "preserve_dv_hdr10plus_combo", False)
            or generate_hdr10plus
        )

        if requires_hdr10plus:
            rpu_input_hevc = self._prepare_hdr10plus_bitstream(
                state, runner, generate=generate_hdr10plus
            )
            if rpu_input_hevc is None:
                return False

        state.rpu_input_hevc = rpu_input_hevc
        if not requires_hdr10plus:
            state.rpu_input_frame_evidence = getattr(state, "encoded_frame_evidence", None)
        if not validate_rpu_frame_parity(
            runner,
            rpu_path=state.rpu_to_use,
            hevc_path=rpu_input_hevc,
            frame_evidence=state.rpu_input_frame_evidence,
        ):
            return False

        self._log("ℹ️  [DV][STEP 6/7] Dynamische Metadaten (DV/HDR10+)", "info")
        if not requires_hdr10plus:
            _report_mux(runner, getattr(req, "input_path", None))
        run_rpu_inject = runner.adapter(
            timeout=_TIMEOUT_RPU_INJECT(),
            label="STEP 6/7 RPU-Injektion",
        )
        if not self._rpu_service.inject_rpu(
            run_rpu_inject,
            input_hevc=rpu_input_hevc,
            input_rpu=state.rpu_to_use,
            output_hevc=files.injected,
        ):
            self._log("❌ [DV][STEP 6/7] ERROR - RPU-Injektion fehlgeschlagen.", "error")
            return False
        if not self._assert_nonempty_file(files.injected, "STEP 6 RPU-Injektion"):
            return False
        if not verify_injected_rpu(
            runner,
            injected_hevc=files.injected,
            expected_rpu=state.rpu_to_use,
            scratch_rpu=files.rpu_verify,
        ):
            return False

        if not requires_hdr10plus:
            return True
        return self._verify_hdr10plus_after_dv(state, runner)

    def _prepare_hdr10plus_bitstream(
        self,
        state: DVPipelineState,
        runner: DVCommandRunner,
        *,
        generate: bool,
    ) -> Path | None:
        files = state.files
        path = getattr(getattr(state, "request", None), "input_path", None)
        report = getattr(runner, "report_file_phase", None)
        if generate:
            self._vlog("[DV+HDR10+][DETAIL] Finalen DV-Encode mit externem HDR10+-Generator analysieren")
            if self._generator_client is None:
                self._log("❌ [DV+HDR10+] Generator-Service ist nicht verfügbar.", "error")
                return None
            self._log("🧠 [DV+HDR10+] Phase: HDR10+-Analyse", "info")
            encoded = getattr(state, "encoded_frame_evidence", None)
            progress = {}
            if path and callable(report):
                progress["progress_path"] = path
                if encoded is not None and encoded.is_reliable_for(files.enc_hevc):
                    progress["expected_frames"] = encoded.count
            generated = self._generator_client.analyze(
                files.enc_hevc, files.hdr10plus_json, **self._analysis_options, **progress,
            )
            if not generated.success:
                reason = generated.message or generated.error or f"Exitcode {generated.returncode}"
                self._temp_state.record_failure(reason=reason, stage="STEP 6/7 HDR10+ Generator")
                self._log(f"❌ [DV+HDR10+] Generator fehlgeschlagen: {reason}", "error")
                return None
            if not self._assert_nonempty_file(files.hdr10plus_json, "DV+HDR10+ Generator JSON"):
                return None
            if generated.frames and generated.frame_count_reliability == "reliable":
                encoded_evidence = getattr(state, "encoded_frame_evidence", None)
                temporal = encoded_evidence.temporal_mapping if encoded_evidence is not None else "unknown"
                state.hdr10plus_frame_evidence = FrameCountEvidence.reliable(
                    generated.frames,
                    source=generated.frame_count_source or "hdr10plus_analysis_actual",
                    path=files.enc_hevc,
                    stage="STEP 6/7 HDR10+-Analyse",
                    temporal_mapping=temporal,
                )
                encoded = encoded_evidence
                if encoded is not None and encoded.is_reliable_for(files.enc_hevc):
                    if encoded.count != generated.frames:
                        reason = (
                            "Encoder-/HDR10+-Analyse-Bildzahl weicht ab: "
                            f"Encode={encoded.count}, Analyse={generated.frames}."
                        )
                        self._temp_state.record_failure(reason=reason, stage="STEP 6/7 HDR10+ Generator")
                        self._log(f"❌ [DV+HDR10+] {reason}", "error")
                        return None
                self._vlog(
                    f"[DV+HDR10+] Analyse vollständig: {generated.frames} Frames "
                    "(verlässliche tatsächliche Analysebildzahl)."
                )

        self._log("🧬 [DV+HDR10+] Phase: HDR10+-Injection", "info")
        if callable(report):
            report(path, HDR_MUX)
        self._vlog("[DV+HDR10+][DETAIL] HDR10+-Metadaten injizieren")
        run_hdr_inject = runner.adapter(
            timeout=_TIMEOUT_RPU_INJECT(), label="DV+HDR10+ Metadata-Injection"
        )
        if not self._hdr10plus_service.inject_metadata(
            run_hdr_inject,
            input_hevc=files.enc_hevc,
            metadata_json=files.hdr10plus_json,
            output_hevc=files.hdr10plus_hevc,
        ):
            self._log(
                "❌ [DV+HDR10+] HDR10+-Metadaten konnten nicht in den Encode injiziert werden.",
                "error",
            )
            return None
        if not self._assert_nonempty_file(files.hdr10plus_hevc, "DV+HDR10+ HDR10+-Injection"):
            return None
        base_evidence = getattr(state, "hdr10plus_frame_evidence", None) or getattr(state, "encoded_frame_evidence", None)
        if base_evidence is not None and base_evidence.is_reliable_for(files.enc_hevc):
            state.rpu_input_frame_evidence = base_evidence.derive_for_metadata_only_output(
                files.hdr10plus_hevc,
                source="hdr10plus_metadata_injection",
                stage="STEP 6/7 HDR10+-Injection",
            )
        else:
            state.rpu_input_frame_evidence = FrameCountEvidence.unknown(
                source="hdr10plus_metadata_injection_no_reliable_input_count",
                path=files.hdr10plus_hevc,
                stage="STEP 6/7 HDR10+-Injection",
            )
        return files.hdr10plus_hevc
    def _verify_hdr10plus_after_dv(
        self, state: DVPipelineState, runner: DVCommandRunner
    ) -> bool:
        files = state.files
        self._vlog("[DV+HDR10+][DETAIL] HDR10+-Nachprüfung vor MP4Box")
        run_hdr_verify = runner.adapter(
            timeout=_TIMEOUT_HEVC_EXTRACT(), label="DV+HDR10+ Metadata-Prüfung"
        )
        if not self._hdr10plus_service.verify_metadata(
            run_hdr_verify,
            source_stream=files.injected,
            scratch_json=files.hdr10plus_verify_json,
            expected_json=files.hdr10plus_json,
        ):
            self._log(
                "❌ [DV+HDR10+] HDR10+-Metadaten sind nach der DV-RPU-Injektion nicht mehr nachweisbar.",
                "error",
            )
            return False
        self._vlog("[DV+HDR10+] Zwischenprüfung: DV und HDR10+ im injizierten HEVC-Bitstream bestätigt.")
        return True
    def validate_rpu_frame_parity(
        self,
        runner: DVCommandRunner,
        *,
        rpu_path: Path,
        hevc_path: Path,
        frame_evidence: FrameCountEvidence | None = None,
        probe_rpu_frame_count: Callable[[DVCommandRunner, Path], int | None] | None = None,
        probe_hevc_frame_count: Callable[[DVCommandRunner, Path], int | None] | None = None,
    ) -> bool:
        """Compare only reliable frame evidence; estimates never pass DV parity."""
        self._log("🧬 [DV] Phase: DV-Prüfung und DV-Injection", "info")
        rpu_probe = probe_rpu_frame_count or self.probe_rpu_frame_count
        rpu_count = rpu_probe(runner, rpu_path)

        hevc_count = None
        evidence = frame_evidence
        if evidence is not None and evidence.is_reliable_for(hevc_path):
            if evidence.temporal_mapping == "changed":
                reason = (
                    "DV-RPU-Zuordnung ist nach einer bildzeitverändernden Verarbeitung nicht sicher; "
                    "gleiche Bildzahl allein reicht nicht als zeitlicher Nachweis."
                )
                self._temp_state.record_failure(reason=reason, stage="STEP 6/7 RPU-Injektion")
                self._log(f"❌ [DV] {reason}", "error")
                return False
            hevc_count = evidence.count
            self._vlog(
                f"[DV][STEP 6/7] HEVC-Bildzahl wiederverwendet: {hevc_count} "
                f"({evidence.source}, {evidence.reliability})."
            )
        elif probe_hevc_frame_count is not None:
            # Compatibility-only fast metadata probe. It must never decode the
            # entire HEVC stream and therefore intentionally does not use
            # ffprobe -count_frames.
            hevc_count = probe_hevc_frame_count(runner, hevc_path)

        if rpu_count is None or hevc_count is None:
            reason = (
                "RPU/Encode-Frame-Parität kann vor der Injection nicht sicher nachgewiesen werden: "
                f"RPU={rpu_count if rpu_count is not None else 'unbekannt'}, "
                f"HEVC={hevc_count if hevc_count is not None else 'unbekannt'}. "
                "Schätzwerte werden nicht als exakter DV-Timeline-Nachweis akzeptiert."
            )
            self._temp_state.record_failure(reason=reason, stage="STEP 6/7 RPU-Injektion")
            self._log(f"❌ [DV] {reason}", "error")
            return False
        if rpu_count == hevc_count:
            self._vlog(f"[DV][STEP 6/7] Frame-Paritaet OK: {rpu_count} Frames.")
            return True
        reason = (
            "RPU/Encode-Frame-Mismatch vor Injection: "
            f"RPU={rpu_count}, HEVC={hevc_count}."
        )
        self._temp_state.record_failure(reason=reason, stage="STEP 6/7 RPU-Injektion")
        self._log(f"❌ [DV] {reason}", "error")
        return False
    def probe_rpu_frame_count(self, runner: DVCommandRunner, path: Path) -> int | None:
        proc = runner.run(
            [self._tools.dovi_tool, "info", "-s", str(path)],
            allow_error=True,
            return_process=True,
            timeout=_TIMEOUT_RPU_EXTRACT(),
            label="DV RPU-Framezählung",
        )
        if proc is None or getattr(proc, "returncode", 1) != 0:
            return None
        text = f"{getattr(proc, 'stdout', '')}\n{getattr(proc, 'stderr', '')}"
        patterns = (
            r"(?im)\bframes?\b\s*[:=]\s*(\d+)",
            r"(?im)\bframe\s+count\b\s*[:=]\s*(\d+)",
            r"(?im)\blength\b\s*[:=]\s*(\d+)\s*frames?",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return int(match.group(1))
        return None
    def probe_hevc_frame_count(self, runner: DVCommandRunner, path: Path) -> int | None:
        proc = runner.run(
            [
                self._tools.ffprobe, "-v", "error",
                "-select_streams", "v:0", "-show_entries",
                "stream=nb_frames", "-of", "default=nw=1", str(path),
            ],
            allow_error=True,
            return_process=True,
            timeout=_TIMEOUT_HEVC_EXTRACT(),
            label="STEP 6/7 HEVC-Frameprüfung",
        )
        if proc is None or getattr(proc, "returncode", 1) != 0:
            return None
        text = str(getattr(proc, "stdout", "") or "")
        for match in re.finditer(r"nb_frames=(\d+)", text):
            value = int(match.group(1))
            if value > 0:
                return value
        return None
    def verify_injected_rpu(
        self,
        runner: DVCommandRunner,
        *,
        injected_hevc: Path,
        expected_rpu: Path,
        scratch_rpu: Path,
    ) -> bool:
        scratch_rpu.unlink(missing_ok=True)
        run_extract = runner.adapter(
            timeout=_TIMEOUT_RPU_EXTRACT(),
            label="STEP 6/7 RPU-Nachprüfung",
        )
        if not self._rpu_service.extract_rpu(
            run_extract,
            input_hevc=injected_hevc,
            output_rpu=scratch_rpu,
        ):
            self._log("❌ [DV] RPU konnte nach der Injection nicht erneut extrahiert werden.", "error")
            return False
        if not self._assert_nonempty_file(scratch_rpu, "STEP 6 RPU-Nachprüfung"):
            return False
        if self.sha256(expected_rpu) != self.sha256(scratch_rpu):
            reason = "RPU-Inhalt nach Injection weicht von der geplanten RPU ab."
            self._temp_state.record_failure(reason=reason, stage="STEP 6/7 RPU-Injektion")
            self._log(f"❌ [DV] {reason}", "error")
            return False
        self._vlog("[DV][STEP 6/7] RPU-Nachprüfung OK (SHA-256 identisch).")
        return True
    @staticmethod
    def sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
