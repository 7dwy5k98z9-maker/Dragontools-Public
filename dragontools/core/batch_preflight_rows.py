from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .batch_preflight_storage import DirectoryChecks, filesystem_preflight, format_gb
from .path_syntax import path_compare_key
from .batch_preflight_decisions import _decision_reasons, _warnings_for
from .batch_preflight_formatting import (
    _audio_summary, _hdr_summary, _pipeline_summary, _profile_summary,
    _subtitle_summary, _target_resolution_summary, _target_summary, _text, _video_summary,
)
from .source_analysis_cache import retain_source_batch

PreviewBuilder = Callable[..., dict[str, Any]]
PROBLEM_SEVERITIES = {"warn", "error"}

def _row_from_preview(
    path: str,
    preview: dict[str, Any],
    *,
    codec: str,
    overwrite_original: bool,
    filesystem_checks: bool,
    checks: DirectoryChecks | None = None,
    reserved: set[str] | None = None,
) -> dict[str, Any]:
    warnings, has_error = _warnings_for(path, preview)
    fs_info: dict[str, Any] = {}
    if filesystem_checks:
        fs_info, fs_warnings, fs_error = filesystem_preflight(
            path,
            preview,
            codec=codec,
            overwrite_original=overwrite_original,
            checks=checks,
            reserved=reserved,
        )
        warnings.extend(fs_warnings)
        has_error = has_error or fs_error
    severity = "error" if has_error else ("warn" if warnings else "ok")
    return {
        "path": path,
        "name": Path(path).name,
        "severity": severity,
        "problem": severity in PROBLEM_SEVERITIES,
        "status": {"ok": "OK", "warn": "Warnung", "error": "Fehler"}[severity],
        "video": _video_summary(preview),
        "target_resolution": _target_resolution_summary(preview),
        "hdr": _hdr_summary(preview),
        "audio": _audio_summary(preview),
        "subtitles": _subtitle_summary(preview),
        "target": _target_summary(preview, fs_info),
        "pipeline": _pipeline_summary(preview),
        "profile": _profile_summary(preview),
        "warnings": warnings,
        "decision_reasons": _decision_reasons(preview, fs_info),
        "filesystem": fs_info,
        "analysis_source": _text(preview.get("analysis_source"), "Unbekannt"),
        "preview": preview,
    }


def _error_row(path: str, exc: Exception) -> dict[str, Any]:
    message = f"Analyse fehlgeschlagen: {exc}"
    return {
        "path": path,
        "name": Path(path).name,
        "severity": "error",
        "problem": True,
        "status": "Fehler",
        "video": "Analyse fehlgeschlagen",
        "target_resolution": "-",
        "hdr": "-",
        "audio": "-",
        "subtitles": "-",
        "target": "-",
        "pipeline": "-",
        "profile": "-",
        "warnings": [message],
        "decision_reasons": [],
        "analysis_source": "Fehler",
        "preview": {},
    }


def _storage_group_key(path_value: str | None) -> str:
    if not path_value:
        return ""
    p = Path(path_value)
    if p.drive:
        return f"drive:{p.drive.lower()}"

    # On POSIX every absolute path has the same anchor ('/'), even when paths
    # live on different mount points.  Grouping by the anchor therefore sums
    # unrelated disks and can create a false batch-space warning.  Find the
    # nearest existing ancestor and group by its actual device id instead.
    current = p
    while True:
        try:
            return f"dev:{current.stat().st_dev}"
        except FileNotFoundError:
            if current.parent == current:
                break
            current = current.parent
        except OSError:
            break

    return f"path:{(p.anchor or str(p.parent)).lower()}"


def _set_row_problem(row: dict[str, Any], *, error: bool = False) -> None:
    if error:
        row["severity"] = "error"
        row["status"] = "Fehler"
    elif row.get("severity") == "ok":
        row["severity"] = "warn"
        row["status"] = "Warnung"
    row["problem"] = row.get("severity") in PROBLEM_SEVERITIES


def _append_row_warning(row: dict[str, Any], message: str, *, error: bool = False) -> None:
    warnings = list(row.get("warnings") or [])
    if message not in warnings:
        warnings.append(message)
    row["warnings"] = warnings
    _set_row_problem(row, error=error)


def _annotate_batch_storage(rows: list[dict[str, Any]]) -> None:
    groups: dict[str, dict[str, Any]] = {}
    move_groups: dict[str, dict[str, Any]] = {}

    for row in rows:
        fs = dict(row.get("filesystem") or {})
        source_size = int(fs.get("source_size") or 0)
        if source_size <= 0:
            continue

        output_key = _storage_group_key(fs.get("output_dir"))
        if output_key:
            group = groups.setdefault(output_key, {"rows": [], "required": 0, "free": fs.get("free_bytes"), "estimated": False})
            group["rows"].append(row)
            group["required"] += fs.get("output_required_bytes", source_size)
            group["estimated"] |= bool(fs.get("estimated_output_bytes"))
            free = fs.get("free_bytes")
            if isinstance(free, int):
                group["free"] = min(group["free"], free) if isinstance(group.get("free"), int) else free

        move_key = _storage_group_key(fs.get("move_target_dir"))
        if move_key:
            group = move_groups.setdefault(move_key, {"rows": [], "required": 0, "free": fs.get("move_free_bytes"), "estimated": False})
            group["rows"].append(row)
            group["required"] += fs.get("move_required_bytes", source_size)
            group["estimated"] |= bool(fs.get("estimated_output_bytes"))
            free = fs.get("move_free_bytes")
            if isinstance(free, int):
                group["free"] = min(group["free"], free) if isinstance(group.get("free"), int) else free

    for group in list(groups.values()) + list(move_groups.values()):
        free = group.get("free")
        required = int(group.get("required") or 0)
        if not isinstance(free, int) or required <= 0:
            continue
        if free < required:
            basis = "Summe des geschätzten Bedarfs mit Reserve" if group["estimated"] else "Summe der Quelldateien"
            message = (
                f"Batch-Speicherwarnung: {basis} auf diesem Ziel "
                f"ist größer als der freie Speicher ({format_gb(required)} geplant, {format_gb(free)} frei)."
            )
            for row in group.get("rows") or []:
                _append_row_warning(row, message)


def build_batch_preflight_rows(
    files: list[str],
    *,
    codec: str = "h265",
    file_overrides: dict[str, dict[str, Any]] | None = None,
    planned_targets: dict[str, Any] | None = None,
    subtitle_rules: dict[str, Any] | None = None,
    overwrite_original: bool = False,
    filesystem_checks: bool = False,
    tools: Any = None,
    preview_builder: PreviewBuilder | None = None,
    preview_options: dict[str, Any] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> list[dict[str, Any]]:
    """
    Erstellt die Tabellenzeilen für den Batch-Preflight.

    Der Default-Preview-Builder wird absichtlich lazy importiert, damit dieser
    reine Kern auch ohne PyQt6 getestet werden kann.
    """
    if preview_builder is None:
        from .rules_preview import build_rules_preview as preview_builder

    if is_cancelled and is_cancelled():
        return []
    retain_source_batch(files)
    overrides = file_overrides or {}
    targets = planned_targets or {}
    rows: list[dict[str, Any]] = []
    checks = DirectoryChecks()
    reserved: set[str] = set()

    for path in files:
        if is_cancelled and is_cancelled():
            return []
        try:
            preview = preview_builder(
                path,
                codec=codec,
                file_override=overrides.get(path),
                planned_target=targets.get(path),
                subtitle_rules=subtitle_rules,
                tools=tools,
                **dict(preview_options or {}),
            )
            rows.append(
                _row_from_preview(
                    path,
                    preview,
                    codec=codec,
                    overwrite_original=overwrite_original,
                    filesystem_checks=filesystem_checks,
                    checks=checks,
                    reserved=reserved,
                )
            )
        except Exception as exc:
            rows.append(_error_row(path, exc))
        if on_progress:
            on_progress(len(rows))

    if is_cancelled and is_cancelled():
        return []
    if filesystem_checks:
        _annotate_batch_storage(rows)
        destinations: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            fs = row.get("filesystem", {})
            targets = {path_compare_key(str(fs[key])) for key in ("move_destination", "final_output_path") if fs.get(key)}
            for target in targets:
                destinations.setdefault(target, []).append(row)
        for colliding_rows in destinations.values():
            if len(colliding_rows) > 1:
                for row in colliding_rows:
                    _append_row_warning(row, "Mehrere Dateien im Stapel haben dasselbe endgültige Ziel.")

    return rows


def split_problem_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ok_rows = [row for row in rows if row.get("severity") == "ok"]
    problem_rows = [row for row in rows if row.get("severity") != "ok"]
    return ok_rows, problem_rows
