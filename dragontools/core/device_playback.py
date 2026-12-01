"""Compare existing media against explicit local playback profiles."""
from dataclasses import dataclass
from pathlib import Path

from .media_metadata import normalize_video_codec
from ..rules.audio_rule_basics import normalize_audio_codec


@dataclass(frozen=True)
class PlaybackProfile:
    key: str
    label: str
    container: str
    video_codec: str
    max_width: int
    max_height: int
    max_depth: int
    hdr10: bool
    audio_codecs: frozenset[str]
    max_channels: int
    subtitle_codecs: frozenset[str]


PLAYBACK_PROFILES = (
    PlaybackProfile("mp4_avc", "MP4 · H.264 · 1080p SDR", "mp4", "h264", 1920, 1080, 8, False,
                    frozenset({"aac"}), 2, frozenset({"mov_text", "tx3g"})),
    PlaybackProfile("mkv_hevc", "MKV · HEVC · 4K HDR10", "mkv", "hevc", 3840, 2160, 10, True,
                    frozenset({"aac", "ac3", "eac3"}), 6, frozenset({"subrip", "srt"})),
    PlaybackProfile("mkv_av1", "MKV · AV1 · 4K HDR10", "mkv", "av1", 3840, 2160, 10, True,
                    frozenset({"aac", "ac3", "eac3", "opus"}), 6, frozenset({"subrip", "srt"})),
)

PLAYBACK_ACTIONS = {
    "direct": "Entspricht dem Profil",
    "remux": "Nur Container ändern",
    "audio": "Audio anpassen",
    "subtitles": "Untertitel anpassen",
    "video": "Video anpassen",
    "unknown": "Manuell prüfen",
}


def _source_container(path, media):
    formats = set(str(getattr(media, "container_format", "") or "").lower().split(","))
    suffix = Path(path).suffix.lower().lstrip(".")
    if "matroska" in formats and suffix in {"mkv", "webm"}:
        return suffix
    if "mp4" in formats and suffix in {"mp4", "m4v", "mov", "3gp", "m4a"}:
        return "mp4" if suffix == "m4v" else suffix
    return next(iter(formats)) if len(formats) == 1 else ""


def source_playback_details(path, media):
    video = getattr(media, "primary_video", None)
    if video is None:
        return {}
    transfer = str(getattr(video, "color_transfer", "") or "").lower()
    hdr_format = str(getattr(video, "hdr_format", "") or "").lower()
    if "hlg" in transfer or "arib-std-b67" in transfer:
        hdr_format = "hlg"
    return {
        "container": _source_container(path, media),
        "trusted": bool(getattr(media, "ffmpeg_stream_indices_trusted", False)),
        "video_codec": normalize_video_codec(video.codec),
        "width": video.width,
        "height": video.height,
        "depth": getattr(video, "bit_depth", None),
        "video_count": len(getattr(media, "video_streams", ()) or (video,)),
        "hdr": bool(hdr_format or getattr(media, "is_hdr", False)),
        "hdr_format": hdr_format,
        "dv": bool(getattr(media, "has_dv", False)),
        "hdr10plus": bool(getattr(media, "has_hdrplus", False)),
        "audio": [(s.index, normalize_audio_codec(s.codec), s.channels) for s in media.audio_streams],
        "subtitles": [(s.index, str(s.codec or "").lower()) for s in media.subtitle_streams],
    }


def _video_changes(source, profile: PlaybackProfile) -> list[str]:
    width, height, depth = (source[key] for key in ("width", "height", "depth"))
    return [
        message for needed, message in (
            (source["video_codec"] and source["video_codec"] != profile.video_codec,
             f"Video {source['video_codec'].upper()} → {profile.video_codec.upper()}"),
            (width and height and (width > profile.max_width or height > profile.max_height),
             f"Auflösung {width}×{height} überschreitet das Profil."),
            (depth and depth > profile.max_depth, f"Video mit {depth} Bit überschreitet das Profil."),
            (source["dv"] or source["hdr10plus"], "Dynamisches HDR ist in diesem Profil nicht vorgesehen."),
            (source["hdr"] and (not profile.hdr10 or source["hdr_format"] != "hdr10"),
             "Das HDR-Signal erfordert eine Anpassung an das Profil."),
        ) if needed
    ]


def _metadata_incomplete(source) -> bool:
    return (
        source["video_count"] != 1
        or not all(source[key] for key in ("container", "video_codec", "width", "height", "depth"))
        or any(not codec or not channels for _, codec, channels in source["audio"])
        or any(not codec for _, codec in source["subtitles"])
    )


def assess_source_playback(source, profile: PlaybackProfile) -> dict:
    if not source or not source["trusted"]:
        return {"action": "unknown", "details": ["Verlässliche Spurübersicht fehlt."]}

    video = _video_changes(source, profile)
    audio = [f"Audio #{index} ({codec.upper()}, {channels} Kanäle): Format oder Kanalzahl anpassen."
             for index, codec, channels in source["audio"]
             if codec and channels and (codec not in profile.audio_codecs or channels > profile.max_channels)]
    subtitles = [f"Untertitel #{index} ({codec}): Format anpassen oder extern speichern."
                 for index, codec in source["subtitles"] if codec and codec not in profile.subtitle_codecs]
    container = ([f"Container {source['container'].upper()} → {profile.container.upper()}"]
                 if source["container"] and source["container"] != profile.container else [])
    details = video + audio + subtitles + container
    if _metadata_incomplete(source):
        return {"action": "unknown", "details": [*details, "Formatdaten oder mehrere Videospuren manuell prüfen."]}
    action = next((name for name, changes in (
        ("video", video), ("audio", audio), ("subtitles", subtitles), ("remux", container),
    ) if changes), "direct")
    return {"action": action, "details": details}
