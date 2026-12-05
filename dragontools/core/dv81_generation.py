"""Eligibility for optional Dolby Vision Profile 8.1 generation."""

from .codec_utils import normalize_target_codec
from .hdr10plus_generation import source_is_hdr10_pq_compatible
from .type_utils import _safe_bool


def dv81_generation_plan(media, *, codec, container, options):
    """Return whether generation is planned and a reason for a skipped request."""
    if not _safe_bool(options.get("dv81_generator_enabled"), False):
        return False, ""
    if getattr(media, "has_dv", False):
        return False, "Quelle enthält bereits Dolby Vision."
    if normalize_target_codec(codec, strict=False) != "h265" or container not in {"mkv", "mp4"}:
        return False, "Dolby Vision 8.1 erzeugen benötigt HEVC in MKV oder MP4."
    if options.get("_sdr_hdr_applied"):
        return True, ""
    eligible, reason = source_is_hdr10_pq_compatible(media)
    return eligible, "" if eligible else reason
