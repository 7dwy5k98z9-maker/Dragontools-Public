"""Dateisystem-, Konflikt- und Speicherpruefungen fuer den Batch-Preflight."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from .disk_space import hdr_remux_workspace_bytes
from .move_conflicts import find_target_conflicts, format_conflict_names
from .path_syntax import path_compare_key
from .rules_preview_common import preview_uses_strip_only


VERY_LOW_FREE_BYTES = 512 * 1024 * 1024
LONG_PATH_WARNING_LENGTH = 240
_MIB = 1024**2


def _planned_storage(preview, source_size):
    staged_ass = bool((preview.get("subtitles") or {}).get("styled_ass_internal"))
    size_mib = (preview.get("video_rate_plan") or {}).get("size_mib")
    if not isinstance(size_mib, int) or size_mib <= 0 or preview_uses_strip_only(preview):
        workspace = hdr_remux_workspace_bytes(source_size) if preview.get("generate_dv81") else 0
        return {
            "output_required_bytes": source_size + max(workspace, source_size if staged_ass else 0),
            "move_required_bytes": source_size,
        }

    estimated = size_mib * _MIB
    sidecar_allowance = max(16 * _MIB, estimated // 20)
    workspace_allowance = 0
    if preview.get("pipeline") in {"dv", "hdrplus"}:
        # Source extraction and intermediate elementary streams may coexist
        # with the final container in these pipelines.
        workspace_allowance = source_size + 2 * estimated
    if preview.get("generate_dv81"):
        workspace_allowance = max(workspace_allowance, hdr_remux_workspace_bytes(estimated))
    return {
        "estimated_output_bytes": estimated,
        "output_required_bytes": estimated + sidecar_allowance + max(
            workspace_allowance, estimated if staged_ass else 0,
        ),
        "move_required_bytes": estimated + sidecar_allowance,
    }


def _text(value: Any, fallback: str = "-") -> str:
    if value is None:
        return fallback
    result = str(value).strip()
    return result or fallback


def _codec_tag(codec: str) -> str:
    return {"h264": "H264", "h265": "H265", "av1": "AV1"}.get(
        str(codec or "").lower(),
        str(codec or "").upper() or "OUT",
    )


def _unique_output_candidate(candidate: Path, reserved: set[str] | None = None) -> Path:
    original = candidate
    counter = 1
    while candidate.exists() or (reserved is not None and path_compare_key(str(candidate)) in reserved):
        candidate = original.with_name(f"{original.stem}_{counter}{original.suffix}")
        counter += 1
    if reserved is not None:
        reserved.add(path_compare_key(str(candidate)))
    return candidate


def _planned_output_paths(
    path: str, *, codec: str, container: str, overwrite_original: bool, reserved: set[str] | None = None,
) -> dict[str, Any]:
    src = Path(path)
    base_dir = src.parent
    if overwrite_original:
        requested = base_dir / "__temp_overwrite__" / f"{src.stem}.{container}"
        output_path = _unique_output_candidate(requested, reserved)
        final_path = src.with_suffix(f".{container}")
    else:
        requested = base_dir / f"{src.stem}_{_codec_tag(codec)}.{container}"
        output_path = _unique_output_candidate(requested, reserved)
        final_path = output_path
    return {
        "output_path": str(output_path),
        "final_output_path": str(final_path),
        "output_dir": str(output_path.parent),
        "requested_output_path": str(requested),
    }


def _nearest_existing_dir(path: Path) -> Path | None:
    current = path
    while True:
        if current.exists():
            return current if current.is_dir() else current.parent
        if current.parent == current:
            return None
        current = current.parent


def _can_write_probe(directory: Path) -> tuple[bool, str | None]:
    base = _nearest_existing_dir(directory)
    if base is None:
        return False, "Kein existierender Elternordner gefunden."
    if not base.exists() or not base.is_dir():
        return False, f"Ziel ist kein Ordner: {base}"

    probe = base / f".dragontools_preflight_{uuid.uuid4().hex}.tmp"
    created = False
    try:
        with open(probe, "xb") as handle:
            created = True
            handle.write(b"ok")
        probe.unlink(missing_ok=True)
        return True, None
    except Exception as exc:
        try:
            if created:
                probe.unlink(missing_ok=True)
        except OSError:
            pass
        return False, str(exc)


def _disk_free(directory: Path) -> int | None:
    base = _nearest_existing_dir(directory)
    if base is None:
        return None
    try:
        return shutil.disk_usage(base).free
    except OSError:
        return None


class DirectoryChecks:
    """Reuse write/free-space checks only within a single preflight run."""

    def __init__(self) -> None:
        self._results: dict[str, tuple[bool, str | None, int | None]] = {}

    def check(self, directory: Path) -> tuple[bool, str | None, int | None]:
        key = path_compare_key(str(directory))
        if key not in self._results:
            writable, error = _can_write_probe(directory)
            self._results[key] = (writable, error, _disk_free(directory))
        return self._results[key]


def format_gb(value: int | None) -> str:
    if value is None:
        return "unbekannt"
    return f"{value / (1024 ** 3):.1f} GB"


def _move_only_preflight(src, move, checks):
    try:
        if not src.is_file():
            return {}, ["Quelldatei zum Verschieben nicht vorhanden."], True
        size = src.stat().st_size
    except OSError as exc:
        return {}, [f"Quelldatei nicht erreichbar: {exc}"], True
    move_info, warnings, error = _move_destination_preflight(dict(move or {}), src, required_bytes=size, checks=checks)
    return {
        "final_output_path": str(src), "source_size": size,
        "output_required_bytes": 0, "move_required_bytes": size, **move_info,
    }, warnings, error


def _overwrite_target_checks(src: Path, final_path: Path, requested: Path) -> tuple[list[str], bool]:
    warnings = []
    blocked = False
    temp_dir = requested.parent
    if temp_dir.exists() and not temp_dir.is_dir():
        warnings.append(f"Temp-Ziel blockiert durch Datei: {temp_dir}")
        blocked = True
    if final_path.exists():
        try:
            final_resolved, input_resolved = final_path.resolve(), src.resolve()
        except Exception:
            final_resolved, input_resolved = final_path, src
        if final_resolved != input_resolved:
            warnings.append(f"Zieldatei existiert bereits: {final_path.name}")
            blocked = True
    if requested.exists():
        warnings.append(f"Alte temporäre Ausgabedatei vorhanden: {requested.name}")
    return warnings, blocked


def filesystem_preflight(
    path: str,
    preview: dict[str, Any],
    *,
    codec: str,
    overwrite_original: bool,
    checks: DirectoryChecks | None = None,
    reserved: set[str] | None = None,
) -> tuple[dict[str, Any], list[str], bool]:
    """Prueft geplante Ausgabe und Verschiebeziel ohne die Fachanalyse zu kennen."""
    info: dict[str, Any] = {}
    warnings: list[str] = []
    error = False
    checks = checks if checks is not None else DirectoryChecks()

    src = Path(path)
    if preview.get("pipeline") == "move_only":
        return _move_only_preflight(src, preview.get("move"), checks)
    source_is_file = src.is_file()
    container = _text(preview.get("target_container"), "mkv").lstrip(".").lower()
    output_codec = preview.get("target_codec") or codec
    paths = _planned_output_paths(
        path,
        codec=output_codec,
        container=container,
        overwrite_original=overwrite_original,
        reserved=reserved if source_is_file else None,
    )
    info.update(paths)

    if not src.exists():
        warnings.append("Quelldatei existiert nicht mehr.")
        return info, warnings, True
    if not source_is_file:
        warnings.append("Quelle ist keine Datei.")
        return info, warnings, True

    try:
        source_size = src.stat().st_size
    except Exception:
        source_size = 0
    info["source_size"] = source_size
    info.update(_planned_storage(preview, source_size))

    output_dir = Path(paths["output_dir"])
    if output_dir.exists() and not output_dir.is_dir():
        warnings.append(f"Ausgabeziel ist kein Ordner: {output_dir}")
        error = True

    can_write, write_error, free = checks.check(output_dir)
    if not can_write:
        warnings.append(f"Ausgabeordner nicht beschreibbar: {write_error}")
        error = True

    output_path = Path(paths["output_path"])
    final_path = Path(paths["final_output_path"])
    if overwrite_original:
        overwrite_warnings, overwrite_blocked = _overwrite_target_checks(
            src, final_path, Path(paths["requested_output_path"]),
        )
        warnings.extend(overwrite_warnings)
        error = error or overwrite_blocked

    for checked_path in (output_path, final_path):
        if len(str(checked_path)) >= LONG_PATH_WARNING_LENGTH:
            warnings.append(f"Langer Pfad kann externe Tools stoeren: {checked_path.name}")
            break

    info["free_bytes"] = free
    if free is not None:
        if free < VERY_LOW_FREE_BYTES:
            warnings.append(f"Sehr wenig freier Speicher am Ausgabeziel: {format_gb(free)}")
            error = True
        elif free < info["output_required_bytes"]:
            basis = "Größenziel mit Reserve" if info.get("estimated_output_bytes") else "Quelldatei"
            warnings.append(
                f"Freier Speicher am Ausgabeziel ist kleiner als der geplante Bedarf ({basis}, "
                f"{format_gb(info['output_required_bytes'])} geplant, {format_gb(free)} frei)."
            )

    move_info, move_warnings, move_error = _move_destination_preflight(
        dict(preview.get("move") or {}), final_path,
        required_bytes=info["move_required_bytes"] if info.get("estimated_output_bytes") else None,
        checks=checks,
    )
    info.update(move_info)
    warnings.extend(move_warnings)
    return info, warnings, error or move_error


def _move_destination_preflight(move: dict[str, Any], final_path: Path, *, required_bytes: int | None, checks: DirectoryChecks):
    info: dict[str, Any] = {}
    warnings: list[str] = []
    error = False
    planned_move = _text(move.get("planned_target"), "")
    if planned_move:
        move_dir = Path(planned_move)
        info["move_target_dir"] = str(move_dir)
        if move_dir.exists() and not move_dir.is_dir():
            warnings.append(f"Verschiebe-Ziel ist kein Ordner: {move_dir}")
            return info, warnings, True
        can_write_move, move_error, move_free = checks.check(move_dir)
        if not can_write_move:
            warnings.append(f"Verschiebe-Ziel nicht beschreibbar: {move_error}")
            error = True
        info["move_free_bytes"] = move_free
        if move_free is not None and move_free < VERY_LOW_FREE_BYTES:
            warnings.append(f"Sehr wenig freier Speicher am Verschiebe-Ziel: {format_gb(move_free)}")
            error = True
        elif move_free is not None and required_bytes is not None and move_free < required_bytes:
            warnings.append(
                "Freier Speicher am Verschiebe-Ziel ist kleiner als das Größenziel mit Reserve "
                f"({format_gb(required_bytes)} geplant, {format_gb(move_free)} frei)."
            )

        destination = move_dir / final_path.name
        info["move_destination"] = str(destination)
        move_conflicts = find_target_conflicts(destination)
        if move_conflicts:
            warnings.append(
                "Verschiebe-Zielkonflikt vorhanden: "
                f"{format_conflict_names(move_conflicts)}"
            )

    return info, warnings, error
