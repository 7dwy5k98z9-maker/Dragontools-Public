"""Container path and result contracts shared by dynamic HDR editing and generation."""
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from .hdr_metadata_file_ownership import metadata_output_conflicts_with_sources


def validate_remux_paths(source, output, *, hdr10plus, dv81, replace_original):
    if not (hdr10plus or dv81):
        raise ValueError("HDR10+ oder Dolby Vision 8.1 auswählen.")
    if source.suffix.casefold() not in {".mkv", ".mp4"} or output.suffix.casefold() != source.suffix.casefold():
        raise ValueError("Unterstützt werden HEVC-HDR-Dateien in MKV oder MP4 mit gleichem Ausgabecontainer.")
    if replace_original:
        if output.absolute() != source.absolute():
            raise ValueError("Beim Ersetzen muss der Zielpfad dem Original entsprechen.")
    elif metadata_output_conflicts_with_sources(output, source) or output.exists() or output.is_symlink():
        raise FileExistsError(f"Ausgabe bereits belegt: {output}")


def media_duration(inventory):
    try:
        duration = float(inventory.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return None
    return duration if duration > 0 and isfinite(duration) else None


@dataclass(frozen=True, slots=True)
class HDRMetadataRemuxResult:
    output: Path | None
    has_hdr10plus: bool
    has_dv81: bool
    duration_s: float | None = None
