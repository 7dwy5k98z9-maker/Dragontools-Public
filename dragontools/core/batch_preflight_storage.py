"""Dateisystem-, Konflikt- und Speicherpruefungen fuer den Batch-Preflight."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from .move_conflicts import find_target_conflicts, format_conflict_names
from .rules_preview_common import preview_uses_strip_only


VERY_LOW_FREE_BYTES = 512 * 1024 * 1024
LONG_PATH_WARNING_LENGTH = 240
_MIB = 1024**2


def _planned_storage(preview, source_size):
    staged_ass = bool((preview.get("subtitles") or {}).get("styled_ass_internal"))
    size_mib = (preview.get("video_rate_plan") or {}).get("size_mib")
    if not isinstance(size_mib, int) or size_mib <= 0 or preview_uses_strip_only(preview):
        return {
            "output_required_bytes": source_size + (source_size if staged_ass else 0),
            "move_required_bytes": source_size,
        }

    estimated = size_mib * _MIB
    sidecar_allowance = max(16 * _MIB, estimated // 20)
    workspace_allowance = 0
    if preview.get("pipeline") in {"dv", "hdrplus"}:
        # Source extraction and intermediate elementary streams may coexist
        # with the final container in these pipelines.
        workspace_allowance = source_size + 2 * estimated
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


def _unique_output_candidate(base_dir: Path, stem: str, tag: str, container: str) -> Path:
    candidate = base_dir / f"{stem}_{tag}.{container}"
    counter = 1
    while candidate.exists():
        candidate = base_dir / f"{stem}_{tag}_{counter}.{container}"
        counter += 1
    return candidate


def _planned_output_paths(path: str, *, codec: str, container: str, overwrite_original: bool) -> dict[str, Any]:
    src = Path(path)
    base_dir = src.parent
    if overwrite_original:
        output_path = base_dir / "__temp_overwrite__" / f"{src.stem}.{container}"
        final_path = src.with_suffix(f".{container}")
    else:
        output_path = _unique_output_candidate(base_dir, src.stem, _codec_tag(codec), container)
        final_path = output_path
    return {
        "output_path": str(output_path),
        "final_output_path": str(final_path),
        "output_dir": str(output_path.parent),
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


def format_gb(value: int | None) -> str:
    if value is None:
        return "unbekannt"
    return f"{value / (1024 ** 3):.1f} GB"


def _move_only_preflight(src, move):
    try:
        if not src.is_file():
            return {}, ["Quelldatei zum Verschieben nicht vorhanden."], True
        size = src.stat().st_size
    except OSError as exc:
        return {}, [f"Quelldatei nicht erreichbar: {exc}"], True
    move_info, warnings, error = _move_destination_preflight(dict(move or {}), src, required_bytes=size)
    return {
        "final_output_path": str(src), "source_size": size,
        "output_required_bytes": 0, "move_required_bytes": size, **move_info,
    }, warnings, error


def filesystem_preflight(
    path: str,
    preview: dict[str, Any],
    *,
    codec: str,
    overwrite_original: bool,
) -> tuple[dict[str, Any], list[str], bool]:
    """Prueft geplante Ausgabe und Verschiebeziel ohne die Fachanalyse zu kennen."""
    info: dict[str, Any] = {}
    warnings: list[str] = []
    error = False

    src = Path(path)
    if preview.get("pipeline") == "move_only":
        return _move_only_preflight(src, preview.get("move"))
    container = _text(preview.get("target_container"), "mkv").lstrip(".").lower()
    output_codec = (preview.get("target_codec") or codec) if preview_uses_strip_only(preview) else codec
    paths = _planned_output_paths(
        path,
        codec=output_codec,
        container=container,
        overwrite_original=overwrite_original,
    )
    info.update(paths)

    if not src.exists():
        warnings.append("Quelldatei existiert nicht mehr.")
        return info, warnings, True
    if not src.is_file():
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

    can_write, write_error = _can_write_probe(output_dir)
    if not can_write:
        warnings.append(f"Ausgabeordner nicht beschreibbar: {write_error}")
        error = True

    output_path = Path(paths["output_path"])
    final_path = Path(paths["final_output_path"])
    if overwrite_original:
        temp_dir = output_path.parent
        if temp_dir.exists() and not temp_dir.is_dir():
            warnings.append(f"Temp-Ziel blockiert durch Datei: {temp_dir}")
            error = True
        if final_path.exists():
            try:
                final_resolved = final_path.resolve()
                input_resolved = src.resolve()
            except Exception:
                final_resolved = final_path
                input_resolved = src
            if final_resolved != input_resolved:
                warnings.append(f"Zieldatei existiert bereits: {final_path.name}")
                error = True
        if output_path.exists():
            warnings.append(f"Alte temporäre Ausgabedatei vorhanden: {output_path.name}")

    for checked_path in (output_path, final_path):
        if len(str(checked_path)) >= LONG_PATH_WARNING_LENGTH:
            warnings.append(f"Langer Pfad kann externe Tools stoeren: {checked_path.name}")
            break

    free = _disk_free(output_dir)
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
    )
    info.update(move_info)
    warnings.extend(move_warnings)
    return info, warnings, error or move_error


def _move_destination_preflight(move: dict[str, Any], final_path: Path, *, required_bytes: int | None):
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
        can_write_move, move_error = _can_write_probe(move_dir)
        if not can_write_move:
            warnings.append(f"Verschiebe-Ziel nicht beschreibbar: {move_error}")
            error = True
        move_free = _disk_free(move_dir)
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
