"""Compare existing media against explicit local playback profiles."""
from dataclasses import dataclass
from pathlib import Path

from .media_analyzer_subtitle_streams import _normalize_subtitle_codec
from .media_metadata import _parse_frame_rate_fraction, normalize_video_codec
from ..rules.audio_rule_basics import normalize_audio_codec


@dataclass(frozen=True)
class PlaybackProfile:
    key: str
    label: str
    containers: frozenset[str]
    video_codecs: frozenset[str]
    max_width: int
    max_height: int
    max_depth: int
    hdr_formats: frozenset[str]
    audio_codecs: frozenset[str]
    max_channels: int
    subtitle_codecs: frozenset[str]
    max_fps: float = 0
    max_video_bitrate_kbps: int = 0
    container_codec_pairs: frozenset[tuple[str, str]] = frozenset()


PLAYBACK_HDR_FORMATS = {
    "sdr": "SDR",
    "hdr10": "HDR10",
    "hlg": "HLG",
    "hdr10plus": "HDR10+",
    "dolby_vision": "Dolby Vision",
}


PLAYBACK_PROFILES = (
    PlaybackProfile("mp4_avc", "MP4 · H.264 · 1080p SDR", frozenset({"mp4"}), frozenset({"h264"}),
                    1920, 1080, 8, frozenset({"sdr"}), frozenset({"aac"}), 2, frozenset({"mov_text"})),
    PlaybackProfile("mkv_hevc", "MKV · HEVC · 4K HDR10", frozenset({"mkv"}), frozenset({"hevc"}),
                    3840, 2160, 10, frozenset({"sdr", "hdr10"}), frozenset({"aac", "ac3", "eac3"}),
                    6, frozenset({"subrip"})),
    PlaybackProfile("mkv_av1", "MKV · AV1 · 4K HDR10", frozenset({"mkv"}), frozenset({"av1"}),
                    3840, 2160, 10, frozenset({"sdr", "hdr10"}), frozenset({"aac", "ac3", "eac3", "opus"}),
                    6, frozenset({"subrip"})),
    PlaybackProfile("lg_b5_dv", "LG B5 · Dolby Vision / HDR10", frozenset({"mkv", "mp4"}), frozenset({"hevc"}),
                    3840, 2160, 10, frozenset({"sdr", "hdr10", "hlg", "dolby_vision"}),
                    frozenset({"aac", "ac3", "eac3"}), 8, frozenset({"subrip", "mov_text"}), max_fps=120),
)

SET_KEY_CONVERSION_PLAYBACK = "conversion/h265_playback_target"
CONVERSION_PLAYBACK_PRESETS = {
    "": "Eigene Einstellungen",
    "lg_b5_dv": "LG B5 · Dolby Vision / HDR10",
    "dv_hdr10plus_b": "Dolby Vision + HDR10+ Profil B",
}


def apply_conversion_playback(options, key):
    if key not in {"lg_b5_dv", "dv_hdr10plus_b"}:
        return options
    generate_b = key == "dv_hdr10plus_b"
    return {**options, "preserve_dv": True, "preserve_hdrplus": False,
            "hdr10plus_generator_enabled": generate_b,
            "hdr10plus_profile": "B" if generate_b else options.get("hdr10plus_profile", "A")}

PLAYBACK_ACTIONS = {
    "direct": "Entspricht dem Profil",
    "remux": "Nur Container ändern",
    "audio": "Audio anpassen",
    "subtitles": "Untertitel anpassen",
    "video": "Video anpassen",
    "unknown": "Manuell prüfen",
}


def normalize_playback_container(value: str) -> str:
    return {"matroska": "mkv", "ts": "mpegts", "m2ts": "mpegts"}.get(value, value)


def _source_container(path, media):
    formats = {item.strip() for item in str(getattr(media, "container_format", "") or "").lower().split(",")}
    suffix = Path(path).suffix.lower().lstrip(".")
    if "matroska" in formats and suffix in {"mkv", "webm"}:
        return suffix
    if "mp4" in formats and suffix in {"mp4", "m4v", "mov", "3gp", "m4a"}:
        return "mp4" if suffix == "m4v" else suffix
    return normalize_playback_container(next(iter(formats))) if len(formats) == 1 else ""


def source_playback_details(path, media):
    video = getattr(media, "primary_video", None)
    if video is None:
        return {}
    transfer = str(getattr(video, "color_transfer", "") or "").lower()
    hdr_format = str(getattr(video, "hdr_format", "") or "").lower()
    if "hlg" in transfer or "arib-std-b67" in transfer:
        hdr_format = "hlg"
    fps = _parse_frame_rate_fraction(getattr(video, "frame_rate", None))
    bitrate = getattr(video, "bitrate", None)
    return {
        "container": _source_container(path, media),
        "trusted": bool(getattr(media, "ffmpeg_stream_indices_trusted", False)),
        "video_codec": normalize_video_codec(video.codec),
        "width": video.width,
        "height": video.height,
        "depth": getattr(video, "bit_depth", None),
        "fps": round(float(fps), 3) if fps is not None else None,
        "variable_fps": getattr(video, "frame_rate_mode", None) == "VFR",
        "video_bitrate_kbps": bitrate / 1000 if bitrate and bitrate > 0 else None,
        "video_count": len(getattr(media, "video_streams", ()) or (video,)),
        "hdr": bool(hdr_format or getattr(media, "is_hdr", False)),
        "hdr_format": hdr_format,
        "dv": bool(getattr(media, "has_dv", False)),
        "hdr10plus": bool(getattr(media, "has_hdrplus", False)),
        "audio": [(s.index, normalize_audio_codec(s.codec), s.channels) for s in media.audio_streams],
        "subtitles": [(s.index, _normalize_subtitle_codec(s.codec)) for s in media.subtitle_streams],
    }


def _source_hdr_formats(source) -> set[str]:
    dynamic_formats = {name for flag, name in (("dv", "dolby_vision"), ("hdr10plus", "hdr10plus")) if source[flag]}
    if dynamic_formats:
        return dynamic_formats
    if source["hdr"]:
        return {source["hdr_format"]}
    return {"sdr"}


def _video_changes(source, profile: PlaybackProfile, hdr_formats: set[str]) -> list[str]:
    width, height, depth = (source[key] for key in ("width", "height", "depth"))
    fps = source.get("fps")
    bitrate = source.get("video_bitrate_kbps")
    unsupported_hdr = hdr_formats.intersection(PLAYBACK_HDR_FORMATS).difference(profile.hdr_formats)
    video_targets = ", ".join(sorted(profile.video_codecs)).upper()
    return [
        message for needed, message in (
            (source["video_codec"] and source["video_codec"] not in profile.video_codecs,
             f"Video {source['video_codec'].upper()} → {video_targets}"),
            (width and height and (width > profile.max_width or height > profile.max_height)
             and not source.get("autocrop_pending"),
             f"Auflösung {width}×{height} überschreitet das Profil."),
            (depth and depth > profile.max_depth, f"Video mit {depth} Bit überschreitet das Profil."),
            (unsupported_hdr, "Bildsignal außerhalb des Profils: "
             + ", ".join(PLAYBACK_HDR_FORMATS[name] for name in sorted(unsupported_hdr)) + "."),
            (profile.max_fps and fps and fps > profile.max_fps,
             f"Bildrate {fps} fps überschreitet {profile.max_fps:g} fps."),
            (profile.max_video_bitrate_kbps and bitrate and bitrate > profile.max_video_bitrate_kbps,
             f"Video-Durchschnittsbitrate {bitrate} kbit/s überschreitet {profile.max_video_bitrate_kbps} kbit/s."),
        ) if needed
    ]


def _metadata_incomplete(source) -> bool:
    return (
        source["video_count"] != 1
        or not all(source[key] for key in ("container", "video_codec", "width", "height", "depth"))
        or any(not codec or not channels for _, codec, channels in source["audio"])
        or any(not codec for _, codec in source["subtitles"])
    )


def _missing_profile_evidence(source, profile: PlaybackProfile, hdr_formats: set[str]) -> list[str]:
    return [message for needed, message in (
        (_metadata_incomplete(source), "Formatdaten oder mehrere Videospuren manuell prüfen."),
        (hdr_formats.difference(PLAYBACK_HDR_FORMATS), "Das HDR-Format konnte nicht eindeutig bestimmt werden."),
        (profile.max_fps and not source.get("fps"), "Bildrate für den Grenzwert fehlt."),
        (profile.max_fps and source.get("variable_fps"), "Variable Bildrate: Spitzenbildrate manuell prüfen."),
        (profile.max_video_bitrate_kbps and not source.get("video_bitrate_kbps"),
         "Video-Durchschnittsbitrate für den Grenzwert fehlt."),
        (source.get("autocrop_pending") and ((source.get("width") or 0) > profile.max_width
                                            or (source.get("height") or 0) > profile.max_height),
         "Auflösung nach Auto-Crop für den Grenzwert prüfen."),
    ) if needed]


def assess_source_playback(source, profile: PlaybackProfile) -> dict:
    if not source or not source["trusted"]:
        return {"action": "unknown", "details": ["Verlässliche Spurübersicht fehlt."]}

    hdr_formats = _source_hdr_formats(source)
    video = _video_changes(source, profile, hdr_formats)
    audio = [f"Audio #{index} ({codec.upper()}, {channels} Kanäle): Format oder Kanalzahl anpassen."
             for index, codec, channels in source["audio"]
             if codec and channels and (codec not in profile.audio_codecs or channels > profile.max_channels)]
    subtitles = [f"Untertitel #{index} ({codec}): Format anpassen oder extern speichern."
                 for index, codec in source["subtitles"]
                 if codec and _normalize_subtitle_codec(codec) not in profile.subtitle_codecs]
    container_targets = ", ".join(sorted(profile.containers)).upper()
    container = ([f"Container {source['container'].upper()} → {container_targets}"]
                 if source["container"] and source["container"] not in profile.containers else [])
    _check_container_codec_pair(source, profile, video, container)
    details = video + audio + subtitles + container
    missing = _missing_profile_evidence(source, profile, hdr_formats)
    if missing:
        return {"action": "unknown", "details": details + missing}
    action = next((name for name, changes in (
        ("video", video), ("audio", audio), ("subtitles", subtitles), ("remux", container),
    ) if changes), "direct")
    return {"action": action, "details": details}


def _check_container_codec_pair(source, profile, video, container):
    pair = source["container"], source["video_codec"]
    allowed = profile.container_codec_pairs
    if not allowed or not all(pair) or pair in allowed:
        return
    message = f"Kombination {pair[0].upper()} / {pair[1].upper()} liegt außerhalb des Profils."
    replacements = sorted(name for name, codec in allowed if codec == pair[1])
    if replacements:
        container.append(f"{message} Möglicher Zielcontainer: {', '.join(replacements).upper()}.")
    else:
        video.append(message)
