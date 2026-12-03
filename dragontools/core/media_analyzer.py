# -*- coding: utf-8 -*-
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .media_analyzer_io import (
    _fp_streams_by_type,
    _mi_audio_tracks,
    _mi_general_track,
    _mi_text_tracks,
    _mi_video_tracks,
    _run_ffprobe_json,
    _run_mediainfo_json,
)
from .media_analyzer_dynamic_hdr import apply_hdr10plus_frame_fallback
from .media_analyzer_metadata import collect_video_metadata, log_video_metadata
from .media_analyzer_mkv import as_media_tracks, identify_matroska
from .media_analyzer_result import build_media_info
from .media_analyzer_streams import (
    _build_audio_streams,
    _build_subtitle_streams,
    _build_video_streams,
)
from .media_hdr_detection import detect_hdr_from_mediainfo_track
from .media_metadata import build_pix_fmt_from_mediainfo
from .mediainfo_probe_settings import DEFAULT_MEDIAINFO_PROBES, read_mediainfo_probe_settings
from .models import MediaInfo
from .process_runner import run_analysis_tool
from .source_analysis_cache import (
    require_analysis_running, share_source_analysis, source_analysis_key,
)
from .tool_paths import ToolPaths, get_tool_paths


@dataclass(frozen=True, slots=True)
class MediaInfoHdrInspection:
    """Ergebnis einer reinen MediaInfo-Prüfung dynamischer HDR-Metadaten."""

    available: bool
    video_found: bool
    dolby_vision: bool
    dolby_vision_profile: str | None
    hdr10plus: bool
    warnings: tuple[str, ...] = ()

    @property
    def conclusive(self) -> bool:
        return self.available and self.video_found


@dataclass(frozen=True, slots=True)
class MediaAnalysis:
    media_info: MediaInfo
    mediainfo_json: dict
    ffprobe_json: dict
    mkvmerge_json: dict


def inspect_dynamic_hdr_with_mediainfo(
    path: str,
    tools: ToolPaths | None = None,
) -> MediaInfoHdrInspection:
    """Prüft DV/HDR10+ ausschließlich über MediaInfo am fertigen Container."""
    resolved_tools = tools or get_tool_paths()
    payload, warnings, available = _run_mediainfo_json(path, resolved_tools, verify_output=True)
    videos = _mi_video_tracks(payload) if payload else []
    if not available or not videos:
        return MediaInfoHdrInspection(
            available=available,
            video_found=bool(videos),
            dolby_vision=False,
            dolby_vision_profile=None,
            hdr10plus=False,
            warnings=tuple(warnings),
        )

    _is_hdr, has_hdr10plus, dv_profile = detect_hdr_from_mediainfo_track(videos[0])
    return MediaInfoHdrInspection(
        available=True,
        video_found=True,
        dolby_vision=dv_profile is not None,
        dolby_vision_profile=dv_profile,
        hdr10plus=bool(has_hdr10plus),
        warnings=tuple(warnings),
    )


def analyze_media(path: str, tools: ToolPaths | None = None, *, run_process=None) -> MediaInfo:
    return analyze_media_with_details(path, tools, run_process=run_process).media_info


def analyze_media_with_details(
    path: str,
    tools: ToolPaths | None = None,
    *,
    run_process=None,
    on_probe: Callable[[MediaAnalysis], None] | None = None,
    _probe_plan=None,
    _wants_preliminary: Callable[[], bool] | None = None,
) -> MediaAnalysis:
    """Keep the original probe results for the dialog and publish the stream inventory early."""
    tools = tools or get_tool_paths()
    runner = {"run_process": run_process} if run_process is not None else {}
    plan = _probe_plan if _probe_plan is not None else read_mediainfo_probe_settings()
    mi_options = dict(runner)
    if plan.attempts != DEFAULT_MEDIAINFO_PROBES.attempts:
        mi_options["attempts"] = plan.attempts
    mi_json, mi_warnings = {}, []
    if plan.mediainfo_first:
        mi_json, mi_warnings, _ = _run_mediainfo_json(path, tools, **mi_options)

    fp_json, warnings = _run_ffprobe_json(path, tools, **runner)
    has_ffprobe_tracks = any(_fp_streams_by_type(fp_json, kind) for kind in ("video", "audio", "subtitle"))
    mkv_json = {}
    if not has_ffprobe_tracks:
        if fp_json:
            warnings.append("ffprobe lieferte keine verwendbaren Spuren.")
        mkv_json, mkv_warnings = identify_matroska(path, tools, **runner)
        warnings.extend(mkv_warnings)

    mkv_tracks = as_media_tracks(mkv_json)
    probe_source = "ffprobe" if has_ffprobe_tracks else ""
    if mkv_tracks:
        probe_source = "MKVToolNix"
    if (on_probe is not None and probe_source and not plan.mediainfo_first
            and (_wants_preliminary is None or _wants_preliminary())):
        preliminary = _build_analysis(
            path, tools, mkv_tracks, fp_json, probe_source, list(warnings), probe_frames=False,
        )
        on_probe(MediaAnalysis(preliminary, {}, fp_json, mkv_json))

    if not plan.mediainfo_first:
        mi_json, mi_warnings, _ = _run_mediainfo_json(path, tools, **mi_options)
    warnings.extend(mi_warnings)
    sources = [name for name in ("MediaInfo.exe" if mi_json else "", probe_source) if name]
    if not sources:
        warnings.append("Keine Analysequelle lieferte verwendbare Spuren.")
    info = _build_analysis(
        path, tools, mi_json or mkv_tracks, fp_json, " + ".join(sources) or "Unbekannt",
        warnings, run_process=run_process,
    )
    return MediaAnalysis(info, mi_json, fp_json, mkv_json)


def analyze_source_media(
    path: str, tools: ToolPaths | None = None, *, run_process=None, is_cancelled=None,
) -> MediaInfo:
    return analyze_source_with_details(
        path, tools, run_process=run_process, is_cancelled=is_cancelled,
    ).media_info


def analyze_source_with_details(
    path: str, tools: ToolPaths | None = None, *, run_process=None,
    on_probe: Callable[[MediaAnalysis], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> MediaAnalysis:
    """Share source analysis between the queue, preview and converter."""
    tools = tools or get_tool_paths()
    plan = read_mediainfo_probe_settings()
    require_analysis_running(is_cancelled)

    def read_key():
        return source_analysis_key(path, tools, plan=plan)

    def run_while_active(command, **kwargs):
        require_analysis_running(is_cancelled)
        result = (run_process or run_analysis_tool)(command, **kwargs)
        require_analysis_running(is_cancelled)
        return result

    def probe(publish, wants_preliminary=None):
        return analyze_media_with_details(
            path, tools, run_process=run_while_active if is_cancelled is not None else run_process,
            on_probe=publish,
            _probe_plan=plan, _wants_preliminary=wants_preliminary,
        )

    for attempt in range(2):
        try:
            key = read_key()
        except OSError:
            if attempt:
                raise
            return probe(on_probe)
        result = share_source_analysis(
            key, probe, is_current=lambda: _source_key_matches(read_key, key),
            on_probe=on_probe, is_cancelled=is_cancelled,
        )
        if result is not None:
            return result
    raise OSError("Die Quelle oder ein Prüfprogramm wurde während der Medienanalyse wiederholt geändert.")


def _source_key_matches(read_key, key):
    try:
        return read_key() == key
    except OSError:
        return False


def _build_analysis(
    path: str,
    tools: ToolPaths,
    mi_json: dict,
    fp_json: dict,
    analysis_source: str,
    warnings: list[str],
    *,
    run_process=None,
    probe_frames: bool = True,
) -> MediaInfo:

    mi_general = _mi_general_track(mi_json)
    mi_videos = _mi_video_tracks(mi_json)
    mi_audios = _mi_audio_tracks(mi_json)
    mi_texts = _mi_text_tracks(mi_json)
    fp_videos = _fp_streams_by_type(fp_json, "video")
    fp_audios = _fp_streams_by_type(fp_json, "audio")
    fp_subtitles = _fp_streams_by_type(fp_json, "subtitle")

    video_streams = _build_video_streams(mi_videos, fp_videos, mi_json, warnings)
    frame_hdr_fallback = probe_frames and apply_hdr10plus_frame_fallback(
        path, tools, video_streams, warnings,
        **({"run_process": run_process} if run_process is not None else {}),
    )
    if frame_hdr_fallback:
        analysis_source += " + ffprobe-Frame-HDR"
    audio_streams = _build_audio_streams(mi_audios, fp_audios, warnings)
    subtitle_streams = _build_subtitle_streams(mi_texts, fp_subtitles, warnings)
    metadata = collect_video_metadata(
        video_streams, mi_videos, fp_videos, analysis_warnings=warnings
    )
    if probe_frames:
        log_video_metadata(
            analysis_source=analysis_source,
            video_streams=video_streams,
            metadata=metadata,
        )
    return build_media_info(
        path=path,
        mi_general=mi_general,
        ffprobe_json=fp_json,
        video_streams=video_streams,
        audio_streams=audio_streams,
        subtitle_streams=subtitle_streams,
        metadata=metadata,
        analysis_source=analysis_source,
        analysis_warnings=warnings,
    )
