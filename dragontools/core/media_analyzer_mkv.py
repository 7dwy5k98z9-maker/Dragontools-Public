"""Use MKVToolNix for track metadata when ffprobe cannot read the container."""
from __future__ import annotations

import json
from pathlib import Path

from .media_analyzer_io import AnalysisStoppedError, _PROBE_TIMEOUT_S
from .process_runner import run_analysis_tool, tool_available
from .type_utils import _safe_int
from .video_color import matroska_color_signal


_MATROSKA_SUFFIXES = {".mkv", ".mka", ".mks", ".mk3d", ".webm"}
_TRACK_TYPES = {"video": "Video", "audio": "Audio", "subtitles": "Text"}


def identify_matroska(path, tools, *, run_process=None) -> tuple[dict, list[str]]:
    if Path(path).suffix.lower() not in _MATROSKA_SUFFIXES:
        return {}, []
    exe = getattr(tools, "mkvmerge", "")
    if not exe or not tool_available(exe):
        return {}, ["MKVToolNix (mkvmerge) nicht gefunden."]
    try:
        # Exit code 1 can carry a usable identification with warnings.
        result = (run_process or run_analysis_tool)(
            [exe, "-J", path], timeout=_PROBE_TIMEOUT_S, allow_error=True,
        )
        if result.returncode not in {0, 1}:
            raise RuntimeError(result.stderr or f"mkvmerge meldete Exitcode {result.returncode}.")
        data = json.loads(result.stdout or "{}")
        if not as_media_tracks(data):
            raise ValueError("keine verwendbaren Matroska-Spuren")
        return data, [str(warning) for warning in (data.get("warnings") or [])]
    except AnalysisStoppedError:
        raise
    except Exception as exc:
        return {}, [f"MKVToolNix-Analyse fehlgeschlagen: {exc}"]


def as_media_tracks(payload: dict) -> dict:
    """Adapt descriptive metadata without turning MKVToolNix IDs into FFmpeg indices."""
    if not isinstance(payload, dict) or not isinstance(payload.get("tracks"), list):
        return {}
    tracks = []
    for row in payload["tracks"]:
        if not isinstance(row, dict) or row.get("type") not in _TRACK_TYPES:
            continue
        props = row.get("properties")
        if not isinstance(props, dict):
            props = {}
        width, _, height = str(props.get("pixel_dimensions") or "").partition("x")
        default_duration = _safe_int(props.get("default_duration"), 0)
        tracks.append({
            "@type": _TRACK_TYPES[row["type"]],
            "Format": row.get("codec"),
            "CodecID": props.get("codec_id"),
            "Language": props.get("language_ietf") or props.get("language"),
            "Title": props.get("track_name"),
            "Default": props.get("default_track"),
            "Forced": props.get("forced_track"),
            "Width": width,
            "Height": height,
            "FrameRate": 1_000_000_000 / default_duration if default_duration > 0 else None,
            "FrameCount": props.get("tag_number_of_frames"),
            "BitRate": props.get("tag_bps"),
            "Channels": props.get("audio_channels"),
            "BitDepth": props.get("audio_bits_per_sample"),
            "SamplingRate": props.get("audio_sampling_frequency"),
            "_mkv_color_signal": matroska_color_signal(props) if row["type"] == "video" else None,
        })
    if not tracks:
        return {}
    container = payload.get("container")
    if not isinstance(container, dict):
        container = {}
    props = container.get("properties")
    if not isinstance(props, dict):
        props = {}
    duration = _safe_int(props.get("duration"), 0)
    tracks.insert(0, {
        "@type": "General",
        "Format": container.get("type"),
        "Duration": duration / 1_000_000_000 if duration > 0 else None,
    })
    return {"media": {"track": tracks}}
