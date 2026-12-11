"""Use the DVD navigation tables to read actual DVD titles with FFmpeg."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .iso_models import ISOUserAbortError, dvd_fallback_title_id
from .output_probe import OutputProbeData
from .tool_runner import run_tool


def dvd_video_source(path: str) -> Path | None:
    source = Path(path)
    if source.is_file() and source.suffix.casefold() in {".iso", ".img"}:
        return source
    dvd_dir = source if source.name.casefold() == "video_ts" else source / "VIDEO_TS"
    return dvd_dir.parent if (dvd_dir / "VIDEO_TS.IFO").is_file() else None


def dvd_input_args(source: Path, number: int) -> list[str]:
    return ["-f", "dvdvideo", "-title", str(number), "-probesize", "50M", "-analyzeduration", "15000000", "-i", str(source)]


def probe_dvd_title(source, number, *, ffprobe, worker):
    result = run_tool(
        [ffprobe, "-v", "error", *dvd_input_args(source, number),
         "-show_format", "-show_streams", "-show_chapters", "-of", "json"],
        label=f"DVD-Titel {number} prüfen", timeout_s=30, worker=worker,
    )
    if result.aborted or getattr(worker, "abort_requested", False):
        raise ISOUserAbortError("Abgebrochen")
    if result.returncode != 0 or result.timed_out:
        return None, (result.stderr or "FFprobe konnte den DVD-Titel nicht lesen.").strip()
    payload = json.loads(result.stdout)
    fmt = payload.get("format") or {}
    streams = tuple(payload.get("streams") or ())
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0
    probe = OutputProbeData("dvdvideo", duration if math.isfinite(duration) else None,
                            streams, tuple(payload.get("chapters") or ()))
    if not probe.video_streams:
        return None, f"DVD-Titel {number} besitzt keinen lesbaren Videostream."
    return probe, None


def scan_dvd_titles(source, *, ffprobe, worker):
    titles = []
    first_error = None
    for number in range(1, 100):
        probe, error = probe_dvd_title(source, number, ffprobe=ffprobe, worker=worker)
        if probe is None:
            first_error = first_error or error
            message = (error or "").casefold()
            if f"title {number} not found" in message:
                break
            if number == 1 and not (f"title {number}," in message or "pgc" in message):
                return [], first_error
            continue
        titles.append({
            "id": dvd_fallback_title_id(number), "duration": int(probe.duration_s or 0),
            "size": 0, "name": f"DVD-Titel {number}", "chapters": len(probe.chapters),
        })
    return titles, None if titles else first_error


def dvd_source_paths(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    return sorted(path for path in (source / "VIDEO_TS").iterdir()
                  if path.is_file() and path.suffix.casefold() in {".ifo", ".bup", ".vob"})


def dvd_stream_copy_args(probe: OutputProbeData) -> list[str]:
    args = []
    for output_index, stream in enumerate(probe.streams):
        if stream.get("codec_type") == "audio" and (
            int(stream.get("sample_rate") or 0) <= 0 or int(stream.get("channels") or 0) <= 0
        ):
            raise RuntimeError(f"DVD-Tonspur {stream['index']} besitzt keine bestätigte Samplerate oder Kanalzahl.")
        if stream.get("codec_type") not in {"video", "audio", "subtitle"}:
            raise RuntimeError(f"Unerwarteter Spurtyp in DVD-Titel: {stream.get('codec_type')}")
        flags = "+".join(flag for flag, enabled in (stream.get("disposition") or {}).items() if enabled)
        args.extend(("-map", f"0:{stream['index']}", f"-disposition:{output_index}", flags or "0"))
    return args
