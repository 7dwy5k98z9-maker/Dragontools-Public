# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .media_analyzer import MediaAnalysis, analyze_media_with_details
from .media_analyzer_io import _fp_streams_by_type
from .media_hdr_detection import (
    detect_hdr_from_mediainfo_track,
    hdr10plus_profile_from_mediainfo,
    parse_dolby_vision_profile,
)
from .media_metadata import _parse_mediainfo_duration_s
from .models import MediaInfo


MISSING = "—"
_HDR_FORMAT_LABELS = {
    "dolby_vision": "Dolby Vision",
    "hdr10plus": "HDR10+",
    "hdr10": "HDR10",
    "hlg": "HLG",
}


@dataclass(slots=True)
class MediaInfoDisplayDetails:
    source: str = "MediaInfo.exe"
    overview_rows: list[tuple[str, str]] = field(default_factory=list)
    video_rows: list[tuple[str, str]] = field(default_factory=list)
    audio_rows: list[dict[str, str]] = field(default_factory=list)
    subtitle_rows: list[dict[str, str]] = field(default_factory=list)
    raw_text: str = ""
    warning: str | None = None


def build_mediainfo_display_details(
    file_path: str,
    *,
    media_info: MediaInfo | None = None,
    payload: dict[str, Any] | None = None,
    analysis: MediaAnalysis | None = None,
) -> MediaInfoDisplayDetails:
    if payload is None:
        if analysis is None:
            analysis = analyze_media_with_details(file_path)
        payload = analysis.mediainfo_json
        media_info = media_info or analysis.media_info

    tracks = _tracks(payload)
    general = _first_track(tracks, "general")
    videos = _tracks_of_type(tracks, "video")
    audios = _tracks_of_type(tracks, "audio")
    subtitles = _tracks_of_type(tracks, "text")
    menus = _tracks_of_type(tracks, "menu")

    if not tracks or (
        analysis is not None and media_info is not None
        and (len(audios) < len(media_info.audio_streams) or len(subtitles) < len(media_info.subtitle_streams))
    ):
        return _fallback_details(file_path, media_info, analysis)

    return MediaInfoDisplayDetails(
        source="MediaInfo.exe",
        overview_rows=_mediainfo_overview_rows(file_path, general, videos, audios, subtitles, menus),
        video_rows=_build_video_rows(videos[0] if videos else {}, media_info=media_info),
        audio_rows=[_build_audio_row(track, idx) for idx, track in enumerate(audios, start=1)],
        subtitle_rows=[_build_subtitle_row(track, idx) for idx, track in enumerate(subtitles, start=1)],
        raw_text=json.dumps(payload, ensure_ascii=False, indent=2),
    )


def _mediainfo_overview_rows(file_path, general, videos, audios, subtitles, menus) -> list[tuple[str, str]]:
    video_bitrate = _first_number(videos[0] if videos else {}, "BitRate", "BitRate_Nominal")
    audio_bitrate_sum = sum(
        value or 0
        for value in (_first_number(track, "BitRate", "BitRate_Nominal") for track in audios)
    )
    overall_bitrate = _first_number(general, "OverallBitRate", "BitRate")
    estimated_video_bitrate = None
    if not video_bitrate and overall_bitrate and audio_bitrate_sum:
        estimated_video_bitrate = max(0, overall_bitrate - audio_bitrate_sum)

    duration_s = _duration(general.get("Duration"))
    file_size = _first_number(general, "FileSize")
    if not file_size:
        try:
            file_size = Path(file_path).stat().st_size
        except OSError:
            file_size = None

    return [
        ("Container", _join_values(general.get("Format"), general.get("Format_Profile"))),
        ("Dateigröße", _format_size(file_size)),
        ("Dauer", _format_duration(duration_s)),
        ("Gesamtbitrate", _format_bitrate(overall_bitrate)),
        (
            "Videobitrate",
            _format_bitrate(video_bitrate)
            if video_bitrate
            else _format_bitrate(estimated_video_bitrate, suffix=" (geschätzt)"),
        ),
        ("Video", str(len(videos)) if videos else MISSING),
        ("Audio", str(len(audios)) if audios else "0"),
        ("Untertitel", str(len(subtitles)) if subtitles else "0"),
        ("Kapitel/Menüs", str(len(menus)) if menus else "0"),
        ("Analysetool", "MediaInfo.exe"),
    ]

def _fallback_details(
    file_path: str,
    media_info: MediaInfo | None,
    analysis: MediaAnalysis | None,
) -> MediaInfoDisplayDetails:
    if media_info is None:
        return MediaInfoDisplayDetails(
            source="Fallback",
            overview_rows=[
                ("Datei", Path(file_path).name),
                ("Analysetool", "MediaInfo nicht verfügbar"),
            ],
            raw_text="",
            warning="Die Medienanalyse konnte keine Daten liefern.",
        )

    ffprobe = analysis.ffprobe_json if analysis else {}
    mkvmerge = analysis.mkvmerge_json if analysis else {}
    fmt = ffprobe.get("format")
    if not isinstance(fmt, dict):
        fmt = {}
    fp_audio = {stream.get("index"): stream for stream in _fp_streams_by_type(ffprobe, "audio")
                if isinstance(stream.get("index"), int)}
    chapters = ffprobe.get("chapters")
    if not isinstance(chapters, list):
        chapters = []
    chapter_count = len(chapters)
    if not chapter_count and isinstance(mkvmerge.get("chapters"), list):
        chapter_count = sum(_first_number(row, "num_entries") or 0
                            for row in mkvmerge["chapters"] if isinstance(row, dict))
    overview_rows = [
        ("Container", Path(file_path).suffix.lstrip(".").upper() or MISSING),
        ("Dateigröße", _format_size(media_info.size_bytes)),
        ("Dauer", _format_duration(media_info.duration_s)),
        ("Gesamtbitrate", _format_bitrate(fmt.get("bit_rate"))),
        ("Video", str(len(media_info.video_streams))),
        ("Audio", str(len(media_info.audio_streams))),
        ("Untertitel", str(len(media_info.subtitle_streams))),
        ("Kapitel", str(chapter_count) if "chapters" in ffprobe or "chapters" in mkvmerge else MISSING),
        ("Analysetool", media_info.analysis_source),
    ]
    audio_rows = []
    for ordinal, stream in enumerate(media_info.audio_streams, start=1):
        probe = fp_audio.get(stream.index, {})
        audio_rows.append(_build_audio_row({
            "StreamOrder": stream.index if stream.index >= 0 else None,
            "Language": stream.language,
            "Format": stream.codec,
            "Format_Profile": probe.get("profile"),
            "Channels": stream.channels,
            "ChannelLayout": stream.channel_layout,
            "BitRate": stream.bitrate,
            "SamplingRate": probe.get("sample_rate"),
            "Duration": stream.duration_s,
            "Title": stream.title,
            "Default": stream.default,
            "Forced": stream.forced,
        }, ordinal))
    subtitle_rows = [
        _build_subtitle_row({
            "StreamOrder": stream.index if stream.index >= 0 else None,
            "Language": stream.language,
            "Format": stream.codec,
            "Title": stream.title,
            "Default": stream.default,
            "Forced": stream.forced,
        }, ordinal)
        for ordinal, stream in enumerate(media_info.subtitle_streams, start=1)
    ]
    warning = next((message for message in reversed(media_info.analysis_warnings)
                    if message.startswith("MediaInfo ")), None)
    if media_info.analysis_source == "Unbekannt":
        warning = "Keine Analysequelle lieferte verwendbare Spuren."
    return MediaInfoDisplayDetails(
        source=media_info.analysis_source,
        overview_rows=overview_rows,
        video_rows=_fallback_video_rows(media_info, ffprobe),
        audio_rows=audio_rows,
        subtitle_rows=subtitle_rows,
        raw_text=json.dumps(mkvmerge or ffprobe, ensure_ascii=False, indent=2) if mkvmerge or ffprobe else "",
        warning=warning,
    )


def _fallback_video_rows(media_info: MediaInfo, ffprobe: dict) -> list[tuple[str, str]]:
    video = media_info.primary_video
    if video is None:
        return []
    fp_videos = _fp_streams_by_type(ffprobe, "video")
    tags = fp_videos[0].get("tags") if fp_videos else None
    if not isinstance(tags, dict):
        tags = {}
    hdr = _HDR_FORMAT_LABELS.get(video.hdr_format, video.hdr_format)
    if media_info.has_dv and media_info.has_hdrplus:
        hdr = "Dolby Vision / HDR10+"
    return [
        ("Codec", _join_values(video.codec, video.profile)),
        ("Auflösung", f"{video.width}×{video.height}" if video.width and video.height else MISSING),
        ("Framerate", _value(video.frame_rate)),
        ("Framerate-Modus", _value(video.frame_rate_mode)),
        ("Frames", _format_int(video.frame_count or tags.get("NUMBER_OF_FRAMES"))),
        ("Bitrate", _format_bitrate(video.bitrate or tags.get("BPS"))),
        ("Bit-Tiefe", f"{video.bit_depth} Bit" if video.bit_depth else MISSING),
        ("Pixelformat", _value(video.pix_fmt)),
        ("Transfer", _value(video.color_transfer)),
        ("Primärfarben", _value(video.color_primaries)),
        ("HDR-Format", hdr or ("HDR" if media_info.is_hdr else "SDR")),
        *_dynamic_hdr_rows(media_info),
    ]


def _dynamic_hdr_rows(media_info: MediaInfo | None, track: dict[str, Any] | None = None) -> list[tuple[str, str]]:
    if media_info is None:
        track = track or {}
        _, has_hdrplus, _ = detect_hdr_from_mediainfo_track(track)
        hdrplus_profile = hdr10plus_profile_from_mediainfo(track)
        dv = parse_dolby_vision_profile(track)
        has_dv, dv_profile, dv_level, dv_tag = (
            dv["dolby_vision"], dv["dv_profile"], dv["dv_level"], dv["dv_codec_tag"]
        )
    else:
        has_hdrplus = media_info.has_hdrplus
        hdrplus_profile = getattr(media_info.primary_video, "hdr10plus_profile", None)
        has_dv, dv_profile, dv_level, dv_tag = (
            media_info.has_dv, media_info.dv_profile, media_info.dv_level, media_info.dv_codec_tag
        )

    rows = []
    if has_dv:
        rows.append(("Dolby-Vision-Profil", _join_values(
            f"Profil {dv_profile}" if dv_profile else "Nicht eindeutig erkannt",
            f"Level {dv_level}" if dv_level else None,
            dv_tag,
        )))
    if has_hdrplus:
        rows.append(("HDR10+-Profil", f"Profil {hdrplus_profile}" if hdrplus_profile else "Nicht eindeutig erkannt"))
    return rows


def _build_video_rows(track: dict[str, Any], *, media_info: MediaInfo | None) -> list[tuple[str, str]]:
    if not track:
        return []
    width = _first_number(track, "Width")
    height = _first_number(track, "Height")
    hdr_format = _join_values(
        track.get("HDR_Format"),
        str(track.get("HDR_Format_Compatibility") or "").strip(" /"),
    )
    if media_info:
        if media_info.dolby_vision and "dolby vision" not in hdr_format.casefold():
            hdr_format = _join_values(
                "Dolby Vision",
                hdr_format if hdr_format != MISSING else None,
            )
        elif hdr_format == MISSING and media_info.primary_video:
            hdr = media_info.primary_video.hdr_format
            hdr_format = _HDR_FORMAT_LABELS.get(hdr, hdr)

    return [
        ("Stream", _stream_label(track, 1)),
        ("Codec", _join_values(track.get("Format"), track.get("Format_Profile"), track.get("CodecID"))),
        ("Auflösung", f"{_format_int(width)}×{_format_int(height)}" if width and height else MISSING),
        ("Framerate", _fps_label(track.get("FrameRate"), track.get("FrameRate_Num"), track.get("FrameRate_Den"))),
        ("Framerate-Modus", _value(track.get("FrameRate_Mode"))),
        ("Dauer", _format_duration(_duration(track.get("Duration")))),
        ("Frames", _format_int(_first_number(track, "FrameCount"))),
        ("Bitrate", _format_bitrate(_first_number(track, "BitRate", "BitRate_Nominal"))),
        ("Stream-Größe", _format_size(_first_number(track, "StreamSize"))),
        ("Bit-Tiefe", _bit_depth_label(track)),
        ("Chroma", _value(track.get("ChromaSubsampling"))),
        ("Farbraum", _value(track.get("colour_space") or track.get("ColorSpace"))),
        ("Transfer", _value(track.get("transfer_characteristics") or track.get("TransferCharacteristics"))),
        ("Primärfarben", _value(track.get("colour_primaries") or track.get("ColorPrimaries"))),
        ("Matrix", _value(track.get("matrix_coefficients") or track.get("MatrixCoefficients"))),
        ("Farbbereich", _value(track.get("colour_range") or track.get("ColorRange"))),
        ("HDR-Format", _value(hdr_format)),
        *_dynamic_hdr_rows(media_info, track),
        ("Mastering Display", _value(track.get("MasteringDisplay_ColorPrimaries"))),
        ("MaxCLL / MaxFALL", _join_values(track.get("MaxCLL"), track.get("MaxFALL"), separator=" / ")),
        ("Bits/(Pixel*Frame)", _value(track.get("Bits-(Pixel*Frame)") or track.get("Bits__Pixel_Frame_"))),
        ("Encoder", _value(track.get("Encoded_Library") or track.get("WritingLibrary"))),
    ]


def _build_audio_row(track: dict[str, Any], fallback_index: int) -> dict[str, str]:
    return {
        "Spur": _stream_label(track, fallback_index),
        "Sprache": _language_label(track),
        "Codec": _join_values(track.get("Format"), track.get("Format_Profile")),
        "Kanäle": _channels_label(track),
        "Bitrate": _format_bitrate(_first_number(track, "BitRate", "BitRate_Nominal")),
        "Sampling": _sampling_label(track),
        "Dauer": _format_duration(_duration(track.get("Duration"))),
        "Titel": _value(track.get("Title")),
        "Flags": _flags_label(track),
    }


def _build_subtitle_row(track: dict[str, Any], fallback_index: int) -> dict[str, str]:
    return {
        "Spur": _stream_label(track, fallback_index),
        "Sprache": _language_label(track),
        "Format": _join_values(track.get("Format"), track.get("CodecID")),
        "Titel": _value(track.get("Title")),
        "Flags": _flags_label(track),
    }


def _tracks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    media = payload.get("media", {}) if isinstance(payload, dict) else {}
    tracks = media.get("track", []) if isinstance(media, dict) else []
    if isinstance(tracks, dict):
        tracks = [tracks]
    if not isinstance(tracks, list):
        return []
    return [track for track in tracks if isinstance(track, dict)]


def _tracks_of_type(tracks: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [track for track in tracks if str(track.get("@type") or "").lower() == kind]


def _first_track(tracks: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    return next(iter(_tracks_of_type(tracks, kind)), {})


def _first_number(track: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = track.get(key)
        if value in (None, "", "N/A"):
            continue
        try:
            return int(float(str(value).strip().replace(" ", "").replace(",", ".")))
        except (ValueError, OverflowError):
            continue
    return None


def _duration(value: Any) -> float | None:
    return _parse_mediainfo_duration_s(value)


def _value(value: Any, fallback: str = MISSING) -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _join_values(*values: Any, separator: str = " / ") -> str:
    parts = [_value(value, "") for value in values]
    parts = [part for part in parts if part]
    return separator.join(parts) if parts else MISSING


def _format_int(value: Any) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return MISSING
    return f"{number:,}".replace(",", ".")


def _format_size(bytes_value: Any) -> str:
    try:
        size = float(bytes_value)
    except (TypeError, ValueError, OverflowError):
        return MISSING
    if not math.isfinite(size) or size <= 0:
        return MISSING
    units = ("Byte", "KB", "MB", "GB", "TB")
    unit_index = 0
    while size >= 1024 and unit_index < len(units) - 1:
        size /= 1024.0
        unit_index += 1
    if unit_index == 0:
        return f"{int(size)} {units[unit_index]}"
    return f"{size:.2f} {units[unit_index]}"


def _format_bitrate(value: Any, *, suffix: str = "") -> str:
    try:
        bitrate = float(value)
    except (TypeError, ValueError, OverflowError):
        return MISSING
    if not math.isfinite(bitrate) or bitrate <= 0:
        return MISSING
    if bitrate >= 1_000_000:
        return f"{bitrate / 1_000_000:.2f} Mb/s{suffix}"
    if bitrate >= 1000:
        return f"{bitrate / 1000:.0f} kb/s{suffix}"
    return f"{int(bitrate)} b/s{suffix}"


def _format_duration(seconds_value: Any) -> str:
    try:
        seconds = float(seconds_value)
    except (TypeError, ValueError, OverflowError):
        return MISSING
    if not math.isfinite(seconds) or seconds <= 0:
        return MISSING
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    seconds_part = seconds - hours * 3600 - minutes * 60
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds_part:04.1f} ({seconds:.1f}s)"
    return f"{minutes:02d}:{seconds_part:04.1f} ({seconds:.1f}s)"


def _fps_label(frame_rate: Any, numerator: Any = None, denominator: Any = None) -> str:
    if numerator and denominator:
        try:
            num = int(numerator)
            den = int(denominator)
            if den > 0:
                return f"{num}/{den} ({num / den:.3f} fps)"
        except (TypeError, ValueError, OverflowError):
            pass
    text = _value(frame_rate)
    if text == MISSING:
        return MISSING
    try:
        value = float(text.replace(",", "."))
        return f"{value:.3f} fps"
    except ValueError:
        return text


def _bit_depth_label(track: dict[str, Any]) -> str:
    depth = _first_number(track, "BitDepth", "BitDepth/String")
    return f"{depth} Bit" if depth else MISSING


def _channels_label(track: dict[str, Any]) -> str:
    channels = _first_number(track, "Channels")
    layout = _value(track.get("ChannelLayout") or track.get("ChannelLayout_Original"), "")
    if not channels:
        return layout or MISSING
    if channels >= 8:
        base = "7.1"
    elif channels >= 6:
        base = "5.1"
    elif channels == 2:
        base = "Stereo"
    elif channels == 1:
        base = "Mono"
    else:
        base = str(channels)
    return f"{base} ({layout})" if layout else base


def _sampling_label(track: dict[str, Any]) -> str:
    rate = _first_number(track, "SamplingRate")
    if not rate:
        return MISSING
    return f"{rate / 1000:.1f} kHz"


def _language_label(track: dict[str, Any]) -> str:
    language = (
        track.get("Language_String")
        or track.get("Language")
        or track.get("Language_String3")
        or track.get("Language/String")
    )
    return _value(language, "Unbekannt")


def _flags_label(track: dict[str, Any]) -> str:
    flags: list[str] = []
    default = str(track.get("Default") or "").strip().lower()
    forced = str(track.get("Forced") or "").strip().lower()
    if default in {"yes", "true", "1"}:
        flags.append("Default")
    if forced in {"yes", "true", "1"}:
        flags.append("Forced")
    return ", ".join(flags) if flags else MISSING


def _stream_label(track: dict[str, Any], fallback_index: int) -> str:
    for key in ("StreamOrder", "ID", "UniqueID"):
        value = track.get(key)
        if value not in (None, "", "N/A"):
            return f"#{value}"
    return f"#{fallback_index}"
