# -*- coding: utf-8 -*-
from __future__ import annotations

from ..core.models import TargetCodec
from ..core.video_color import canonical_color, color_output_args, primary_color_evidence
from .encoder_args import encoder_10bit_filter_pixel_format


def hdr10_setparams_filter(encoder: str | dict | None = "nvenc") -> str:
    pix_fmt = encoder_10bit_filter_pixel_format(encoder)
    return (
        f"format={pix_fmt},"
        "setparams=range=limited"
        ":colorspace=bt2020nc"
        ":color_primaries=bt2020"
        ":color_trc=smpte2084"
    )


def dv_p5_libplacebo_filter(encoder: str | dict | None = "nvenc") -> str:
    pix_fmt = encoder_10bit_filter_pixel_format(encoder)
    return (
        f"libplacebo=format={pix_fmt}"
        ":colorspace=bt2020nc"
        ":color_primaries=bt2020"
        ":color_trc=smpte2084"
        ":range=tv"
    )


# Compatibility aliases for older imports/tests. Production planning now uses
# the encoder-aware builders above. The generic/default path is CPU/libx265.
HDR10_SETPARAMS_FILTER = hdr10_setparams_filter("cpu")
DV_P5_LIBPLACEBO_FILTER = dv_p5_libplacebo_filter("cpu")

HDR10_OUTPUT_ARGS = [
    "-color_range", "tv",
    "-color_primaries", "bt2020",
    "-color_trc", "smpte2084",
    "-colorspace", "bt2020nc",
]


def _norm(value: object) -> str:
    return str(value or "").strip().lower().replace(" ", "").replace("_", "").replace("-", "")


def _is_pq(value: object) -> bool:
    text = _norm(value)
    return text in {"pq", "smpte2084"} or "smpte2084" in text


def _is_bt2020(value: object) -> bool:
    return "bt2020" in _norm(value)


def _profile_major(value: object) -> int | None:
    try:
        text = str(value or "").split(".", 1)[0].strip()
        return int(text) if text else None
    except (TypeError, ValueError):
        return None


def source_has_hdr10_base(media_info) -> bool:
    """True when the source should be treated as HDR10-compatible BT.2020/PQ."""
    if media_info is None:
        return False

    dv_profile = (
        _profile_major(getattr(media_info, "dv_profile_major", None))
        or _profile_major(getattr(media_info, "dv_profile", None))
        or _profile_major(getattr(media_info, "dolby_vision_profile", None))
    )
    if getattr(media_info, "dolby_vision", False) and dv_profile in {5, 7, 8}:
        return True

    primary_video = getattr(media_info, "primary_video", None)
    if getattr(primary_video, "hdr_format", None) == "hlg" or canonical_color(getattr(primary_video, "color_transfer", None)) == "arib-std-b67":
        return False
    hdr_format = _norm(getattr(primary_video, "hdr_format", None))
    if hdr_format in {"hdr10", "hdr10plus"}:
        return True

    if bool(getattr(media_info, "has_hdr10plus", False)):
        return True

    transfer = (
        getattr(media_info, "transfer_characteristics", None)
        or getattr(primary_video, "color_transfer", None)
    )
    primaries = getattr(primary_video, "color_primaries", None)
    return _is_pq(transfer) and _is_bt2020(primaries)


def should_apply_standard_hdr10_color(media_info, target_codec: str, *, force_hdr: bool = False) -> bool:
    codec_value = getattr(target_codec, "value", target_codec)
    codec = str(codec_value).lower()
    if codec not in {TargetCodec.H265.value, TargetCodec.AV1.value}:
        return False
    return bool(force_hdr) or source_has_hdr10_base(media_info)


def hdr10_output_args(media_info, target_codec: str, *, force_hdr: bool = False) -> list[str]:
    return list(HDR10_OUTPUT_ARGS) if should_apply_standard_hdr10_color(media_info, target_codec, force_hdr=force_hdr) else []


def hlg_output_args(media_info, target_codec: str) -> list[str]:
    evidence = primary_color_evidence(media_info)
    if target_codec not in {"h265", "av1"} or evidence is None or evidence.conflicts:
        return []
    signal = evidence.agreed
    return color_output_args(signal) if signal.complete and signal.transfer == "arib-std-b67" else []
