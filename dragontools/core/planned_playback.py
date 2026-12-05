"""Translate an effective rules preview into projected playback properties."""
from .media_metadata import normalize_video_codec
from .rules_preview_common import preview_uses_strip_only
from ..rules.subtitle_storage import mp4_internal_subtitle_encoder


def _subtitle_codec(container, codec):
    if container == "mp4":
        encoder = mp4_internal_subtitle_encoder(codec)
        if encoder != "copy":
            return encoder
    if container == "mkv" and codec in {"mov_text", "tx3g"}:
        return "subrip"
    return codec


def planned_playback_details(preview):
    source = preview.get("source_playback")
    if not source or not source.get("trusted") or preview.get("video_rate_error"):
        return {}
    strip_only = preview_uses_strip_only(preview)
    container = preview.get("target_container") or ""
    if not container:
        return {}
    size = preview.get("target_video") or {}
    audio = (preview.get("audio") or {}).get("selected_streams", ())
    subtitles = (preview.get("subtitles") or {}).get("stream_copy_candidates", ())
    out = {
        **source,
        "container": container,
        "video_count": 1,
        "audio": [(track["index"], track["target_codec"], track["target_channels"]) for track in audio],
        "subtitles": [(track["index"], _subtitle_codec(container, track["codec"])) for track in subtitles],
    }
    if strip_only:
        if preview.get("generate_hdr10plus"):
            out["hdr10plus"] = True
        if preview.get("generate_dv81"):
            out["dv"] = True
        return out

    rate = preview.get("video_rate_plan") or {}
    video_codec = normalize_video_codec(preview.get("target_codec") or "")
    hdr_conversion = bool(preview.get("sdr_hdr_applied"))
    hdr_uncertain = bool(preview.get("sdr_hdr_requested") and not preview.get("sdr_hdr_capability_known"))
    dv = bool(preview.get("dv_preserved") or preview.get("generate_dv81"))
    hdrplus = bool(preview.get("hdr10plus_preserved") or preview.get("generate_hdr10plus"))
    hdr_format = _output_hdr_format(source, hdr_conversion, hdr_uncertain, video_codec)
    depth = _output_color_depth(source["depth"], video_codec, hdr_conversion or dv or hdrplus)
    out.update(
        video_codec=video_codec, width=size.get("width"), height=size.get("height"), depth=depth,
        autocrop_pending=bool(size.get("autocrop_pending")),
        video_bitrate_kbps=rate.get("average_kbps"),
        hdr=bool(source["hdr"] or hdr_conversion or hdr_uncertain or dv or hdrplus),
        hdr_format=hdr_format, dv=dv, hdr10plus=hdrplus,
    )
    return out


def _output_color_depth(source_depth, codec, requires_10bit):
    if codec == "hevc" or requires_10bit:
        return 10
    valid_depths = {8, 10} if codec == "av1" else {8}
    return source_depth if source_depth in valid_depths else None


def _output_hdr_format(source, converted, uncertain, codec):
    if converted:
        return "hdr10"
    if uncertain or not source["hdr"] or codec not in {"hevc", "av1"}:
        return ""
    if source["hdr_format"] in {"hdr10", "hlg"}:
        return source["hdr_format"]
    return ""
