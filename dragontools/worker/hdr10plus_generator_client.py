# -*- coding: utf-8 -*-
"""Stable DragonTools client for the optional external HDR10+ generator."""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from ..core.hdr10plus_generation import hdr10plus_analysis_width, hdr10plus_summary_frame_count, validate_hdr10plus_json_payload
from ..core.settings_conversion import DEFAULT_HDR10PLUS_TARGET_NITS
from .tool_process_lifecycle import TimeoutMode
from .hdr10plus_generator_frame_contract import validate_generator_frame_contract
from ..core.strict_numbers import nonnegative_integer
from .hdr_metadata_file_ownership import metadata_output_conflicts_with_sources
from .tool_runner import ToolRunResult, run_tool
from .worker_events import HDR_GENERATION, emit_file_phase


DEFAULT_ANALYZE_INACTIVITY_TIMEOUT_S = 600
_SCAN_PROGRESS = re.compile(r"^HDR10\+ scan: (\d+)(?:/(\d+))? frames\b.*?\|\s*(\d+(?:\.\d+)?) fps\b")


def _scan_progress(line: str, expected_frames: int | None) -> dict | None:
    match = _SCAN_PROGRESS.match(line)
    if not match:
        return None
    current, reported, speed = match.groups()
    if "geschätzt" in line or "Metadaten" in line:
        reported = None
    current, total, fps = int(current), expected_frames or int(reported or 0), float(speed)
    if total < current or not total:
        return {"frames": current}
    return {
        "percent": min(99, current * 100 // total),
        "eta": (total - current) / fps if fps > 0 else None,
        "frames": current, "total_frames": total,
    }


def hdr10plus_analysis_options(encoder_options, *, include_profile=True) -> dict:
    options = encoder_options or {}
    width = hdr10plus_analysis_width(options.get("hdr10plus_analysis_width"))
    analysis = {"analysis_width": width} if width != 256 else {}
    if include_profile and str(options.get("hdr10plus_profile", "A")).strip().upper() == "B":
        analysis["profile"] = "B"
        analysis["target_nits"] = options.get("hdr10plus_target_nits", DEFAULT_HDR10PLUS_TARGET_NITS)
    return analysis


def _matches_profile_b(payload, target_nits):
    header = payload.get("JSONInfo")
    return (
        isinstance(header, dict) and header.get("HDR10plusProfile") == "B"
        and all(
            frame.get("BezierCurveData")
            and int(frame.get("TargetedSystemDisplayMaximumLuminance", 0)) == target_nits
            for frame in payload["SceneInfo"]
        )
    )


@dataclass(frozen=True, slots=True)
class HDR10PlusGeneratorResult:
    success: bool
    returncode: int
    command: tuple[str, ...] = ()
    version: str = ""
    error: str = ""
    message: str = ""
    frames: int | None = None
    scenes: int | None = None
    frame_count_source: str = ""
    frame_count_reliability: str = ""
    transfer: str = ""
    input: str = ""
    output: str = ""
    aborted: bool = False
    timed_out: bool = False
    diagnostic_output_preserved: bool = False
    payload: dict[str, Any] = field(default_factory=dict)


def generator_executable_available(executable: str | Path | None) -> bool:
    value = str(executable or "").strip()
    if not value:
        return False
    try:
        if Path(value).is_file():
            return True
    except OSError:
        pass
    return bool(shutil.which(value))


def probe_generator_version(tools, *, worker=None, log=None) -> bool:
    path = str(getattr(tools, "hdr10plus_generator", "") or "")
    if not generator_executable_available(path):
        return False
    result = HDR10PlusGeneratorClient(
        path, worker=worker, log=log,
        ffmpeg_path=getattr(tools, "ffmpeg", "ffmpeg"),
        ffprobe_path=getattr(tools, "ffprobe", "ffprobe"),
    ).probe_version()
    return bool(result.success and result.version)


class HDR10PlusGeneratorClient:
    """Validate the generator's JSON result independently of live progress.

    Contract:
      ``<exe> --version`` -> one JSON object on stdout
      ``<exe> analyze --input <path> --output <json>`` -> one JSON object

    The generated JSON file is owned by the caller/pipeline.  This client never
    remuxes or calls ``hdr10plus_tool``.
    """

    def __init__(
        self,
        executable: str,
        *,
        worker=None,
        log: Callable[[str, str], None] | None = None,
        run_tool_fn: Callable[..., ToolRunResult] = run_tool,
        ffmpeg_path: str | Path | None = None,
        ffprobe_path: str | Path | None = None,
        analysis_width: int | None = None,
    ) -> None:
        self.executable = str(executable or "")
        self.ffmpeg_path = str(ffmpeg_path or "").strip()
        self.ffprobe_path = str(ffprobe_path or "").strip()
        self.analysis_width = hdr10plus_analysis_width(analysis_width)
        self._worker = worker
        self._log = log
        self._run_tool = run_tool_fn

    def build_version_command(self) -> list[str]:
        return [self.executable, "--version"]

    def build_analyze_command(
        self, input_path: str | Path, output_path: str | Path, *,
        analysis_width=None, profile="A", target_nits=DEFAULT_HDR10PLUS_TARGET_NITS,
    ) -> list[str]:
        command = [
            self.executable,
            "analyze",
            "--input",
            str(input_path),
            "--output",
            str(output_path),
        ]
        # DragonTools passes its resolved tool paths explicitly. Standalone use
        # remains portable because the generator CLI falls back to PATH when
        # these optional arguments are omitted.
        if self.ffmpeg_path:
            command.extend(["--ffmpeg", self.ffmpeg_path])
        if self.ffprobe_path:
            command.extend(["--ffprobe", self.ffprobe_path])
        width = self.analysis_width if analysis_width is None else hdr10plus_analysis_width(analysis_width)
        if width != 256:
            command.extend(["--analysis-width", str(width)])
        if profile == "B":
            command.extend(["--profile", profile, "--target-nits", str(target_nits)])
        return command

    def probe_version(self, *, timeout_s: int | float = 15) -> HDR10PlusGeneratorResult:
        return self._invoke(self.build_version_command(), timeout_s=timeout_s, label="HDR10+ Generator Version")

    def analyze(
        self,
        input_path: str | Path,
        output_path: str | Path,
        *,
        timeout_s: int | float | None = DEFAULT_ANALYZE_INACTIVITY_TIMEOUT_S,
        analysis_width: int | None = None,
        profile: str = "A",
        target_nits: int = DEFAULT_HDR10PLUS_TARGET_NITS,
        progress_path: str | Path | None = None,
        expected_frames: int | None = None,
    ) -> HDR10PlusGeneratorResult:
        output = Path(output_path)
        source = Path(input_path)
        if metadata_output_conflicts_with_sources(output, source):
            return HDR10PlusGeneratorResult(False, 2, error="OUTPUT_INPUT_COLLISION", message="Ein- und Ausgabepfad müssen verschieden sein.")
        if profile == "B":
            try:
                target_nits = nonnegative_integer(target_nits)
            except (TypeError, ValueError):
                target_nits = 0
            if not 1 <= target_nits <= 10_000:
                return HDR10PlusGeneratorResult(
                    False, 2, error="INVALID_TARGET_NITS", message="Profil B benötigt eine Referenzhelligkeit von 1–10000 Nits.",
                )
        output.unlink(missing_ok=True)
        expected_frames = self._start_analysis_progress(source, progress_path, timeout_s, expected_frames)
        result = self._invoke(
            self.build_analyze_command(input_path, output, analysis_width=analysis_width, profile=profile, target_nits=target_nits),
            timeout_s=timeout_s,
            label="HDR10+ Generator Analyse",
            activity_file=output,
            timeout_mode="inactivity",
            stderr_line=lambda line: self._progress_line(line, progress_path, expected_frames),
        )
        if not result.success:
            payload, _error = self._read_output_payload(output)
            if payload is not None:
                if callable(self._log):
                    self._log(
                        "⚠️ HDR10+-Generator meldete einen Fehler, hat aber eine gültige JSON erzeugt; "
                        "sie bleibt als untrusted Diagnoseartefakt erhalten.",
                        "warn",
                    )
                return replace(result, diagnostic_output_preserved=True)
            output.unlink(missing_ok=True)
            if profile == "B" and result.error == "INVALID_JSON_RESPONSE":
                return replace(result, message=f"Profil B benötigt HDRPlusGenerator ab 0.3.0. {result.message}")
            return result
        if not output.is_file() or output.stat().st_size <= 0:
            return self._failed_from(result, "OUTPUT_MISSING", "Generator meldet Erfolg, aber hdr10plus.json fehlt oder ist leer.")
        payload, parse_error = self._read_output_payload(output)
        if payload is None:
            output.unlink(missing_ok=True)
            return self._failed_from(result, "OUTPUT_INVALID_JSON", parse_error)

        valid, contract_error = validate_hdr10plus_json_payload(payload)
        if not valid:
            output.unlink(missing_ok=True)
            return self._failed_from(result, "OUTPUT_INVALID_HDR10PLUS", contract_error)
        if profile == "B" and not _matches_profile_b(payload, target_nits):
            output.unlink(missing_ok=True)
            return self._failed_from(
                result, "OUTPUT_PROFILE_MISMATCH", "HDR10+-Metadaten entsprechen nicht dem gewählten Profil B und der Referenzhelligkeit.",
            )

        failed = validate_generator_frame_contract(result, payload, self._failed_from)
        if failed is not None:
            output.unlink(missing_ok=True)
            return failed

        # A generator returning a different output path indicates a stale/wrong
        # process contract.  Missing path fields remain backwards compatible.
        if result.output:
            try:
                reported = Path(result.output).expanduser().resolve(strict=False)
                requested = output.expanduser().resolve(strict=False)
            except OSError:
                reported = Path(result.output)
                requested = output
            if reported != requested:
                output.unlink(missing_ok=True)
                return self._failed_from(
                    result,
                    "OUTPUT_PATH_MISMATCH",
                    f"Generator meldet einen anderen Ausgabepfad ({result.output}) als angefordert ({output}).",
                )
        if result.input and Path(result.input).resolve(strict=False) != source.resolve(strict=False):
            output.unlink(missing_ok=True)
            return self._failed_from(result, "INPUT_PATH_MISMATCH", "Generator meldet einen anderen Eingabepfad als angefordert.")
        return result

    def _invoke(
        self,
        command: list[str],
        *,
        timeout_s: int | float | None,
        label: str,
        activity_file: Path | None = None,
        timeout_mode: TimeoutMode = "absolute",
        stderr_line=None,
    ) -> HDR10PlusGeneratorResult:
        if not generator_executable_available(self.executable):
            return HDR10PlusGeneratorResult(
                False,
                127,
                tuple(command),
                error="TOOL_NOT_FOUND",
                message=f"Dragon HDR10+ Generator nicht gefunden: {self.executable}",
            )
        tool_result = self._run_tool(
            command,
            label=label,
            timeout_s=timeout_s,
            worker=self._worker,
            log=self._log,
            abort_on_request=True,
            activity_file=str(activity_file) if activity_file is not None else None,
            timeout_mode=timeout_mode,
            stderr_line=stderr_line,
        )
        if tool_result.aborted:
            return HDR10PlusGeneratorResult(
                False, tool_result.returncode, tuple(command), error="ABORTED",
                message="HDR10+-Generator wurde abgebrochen.", aborted=True,
                timed_out=tool_result.timed_out,
            )
        if tool_result.timed_out:
            return HDR10PlusGeneratorResult(
                False, tool_result.returncode, tuple(command), error="TIMEOUT",
                message="HDR10+-Generator hat das Zeitlimit überschritten.", timed_out=True,
            )

        payload, parse_error = self._parse_stdout(tool_result.stdout)
        if parse_error:
            return HDR10PlusGeneratorResult(
                False,
                tool_result.returncode,
                tuple(command),
                error="INVALID_JSON_RESPONSE",
                message=parse_error,
            )

        success = payload.get("success") is True and tool_result.returncode == 0
        error = str(payload.get("error") or ("GENERATOR_FAILED" if not success else ""))
        message = str(payload.get("message") or "")
        if tool_result.returncode != 0 and not message:
            message = f"Generator beendete sich mit Exitcode {tool_result.returncode}."
        return HDR10PlusGeneratorResult(
            success=success,
            returncode=tool_result.returncode,
            command=tuple(command),
            version=str(payload.get("version") or ""),
            error=error,
            message=message,
            frames=self._int_or_none(payload.get("frames")),
            scenes=self._int_or_none(payload.get("scenes")),
            frame_count_source=str(payload.get("frame_count_source") or ("analysis_actual" if payload.get("frames") is not None else "")),
            frame_count_reliability=str(payload.get("frame_count_reliability") or ("reliable" if payload.get("frames") is not None else "")),
            transfer=str(payload.get("transfer") or ""),
            input=str(payload.get("input") or ""),
            output=str(payload.get("output") or ""),
            payload=payload,
        )


    def _start_analysis_progress(self, source, progress_path, timeout_s, expected_frames):
        if expected_frames is None and progress_path and self.ffprobe_path and source.suffix.casefold() in {".hevc", ".h265"}:
            expected_frames = self._count_encoded_access_units(source, progress_path, timeout_s)
        if expected_frames and callable(self._log):
            self._log(f"HDR10+ Generator: bestätigte Gesamtbildzahl {expected_frames}.", "info")
        emit_file_phase(self._worker, progress_path, HDR_GENERATION,
                        percent=0 if expected_frames else None, total_frames=expected_frames)
        return expected_frames

    def _count_encoded_access_units(self, source, progress_path, timeout_s):
        # FFmpeg's Annex-B HEVC parser emits one packet per complete access unit.
        # This fallback reads the encoded stream without decoding the pictures.
        emit_file_phase(self._worker, progress_path, "HDR+ Bildzahl ermitteln")
        result = self._run_tool([self.ffprobe_path, "-v", "error", "-select_streams", "v:0", "-count_packets",
            "-show_entries", "stream=nb_read_packets", "-of", "default=nw=1:nk=1", str(source)],
            label="HDR10+ HEVC-Bildzahl", worker=self._worker, log=self._log, abort_on_request=True, timeout_s=timeout_s)
        count = self._int_or_none(str(result.stdout or "").strip())
        return count if result.ok and count and count > 0 else None

    def _progress_line(self, line: str, path=None, expected_frames=None) -> None:
        text = str(line or "").strip()
        if not text:
            return
        if text.startswith("HDR10+ scan:"):
            progress = _scan_progress(text, expected_frames)
            if progress is not None:
                emit_file_phase(self._worker, path, HDR_GENERATION, **progress)
            if callable(self._log):
                self._log(f"🧠 {text}", "info")
            return
        if callable(self._log):
            self._log(f"HDR10+ Generator: {text}", "info")

    @staticmethod
    def _parse_stdout(stdout: str) -> tuple[dict[str, Any], str]:
        text = str(stdout or "").strip()
        if not text:
            return {}, "Generator hat keine maschinenlesbare JSON-Antwort auf stdout geliefert."
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            return {}, f"Generator-stdout ist kein gültiges JSON: {exc}"
        if not isinstance(payload, dict):
            return {}, "Generator-stdout muss genau ein JSON-Objekt enthalten."
        if not isinstance(payload.get("success"), bool):
            return {}, "Generator-JSON enthält kein boolesches Feld 'success'."
        return payload, ""

    @staticmethod
    def _int_or_none(value: object) -> int | None:
        try:
            return nonnegative_integer(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _read_output_payload(output: Path) -> tuple[dict[str, Any] | None, str]:
        try:
            if not output.is_file() or output.stat().st_size <= 0:
                return None, "Erzeugte HDR10+-Datei fehlt oder ist leer."
            payload = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            return None, f"Erzeugte HDR10+-Datei ist kein gültiges JSON: {exc}"
        if not isinstance(payload, dict):
            return None, "Erzeugte HDR10+-Datei muss ein JSON-Objekt enthalten."
        return payload, ""

    @staticmethod
    def _failed_from(result: HDR10PlusGeneratorResult, error: str, message: str) -> HDR10PlusGeneratorResult:
        return HDR10PlusGeneratorResult(
            False,
            result.returncode,
            result.command,
            version=result.version,
            error=error,
            message=message,
            aborted=result.aborted,
            timed_out=result.timed_out,
            diagnostic_output_preserved=result.diagnostic_output_preserved,
            payload=result.payload,
        )


__all__ = [
    "DEFAULT_ANALYZE_INACTIVITY_TIMEOUT_S",
    "HDR10PlusGeneratorClient",
    "HDR10PlusGeneratorResult",
    "generator_executable_available",
    "hdr10plus_analysis_options",
]
