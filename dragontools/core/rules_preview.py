from __future__ import annotations

from .dv81_generation import dv81_generation_plan

from functools import partial
from pathlib import Path
from typing import Any

from .audio_rate_probe import estimate_audio_bitrates
from .encoder_profile_override import effective_encoder_settings
from .device_playback import source_playback_details
from .file_override_normalization import effective_strip_only, is_move_only
from .media_analyzer import analyze_source_media as analyze_media
from .models import normalize_override_dict
from .tool_paths import ToolPaths, get_tool_paths
from .video_rate_control import plan_video_rate, video_rate_description
from .type_utils import _safe_bool
from .rules_preview_audio import build_audio_preview as _build_audio_preview
from .rules_preview_common import enum_value as _value, lang as _lang
from .rules_preview_subtitles import (
    TEXT_TO_SRT_PREVIEW_CODECS,
    build_subtitle_preview as _build_subtitle_preview,
    native_srt_sidecar_indices as _native_srt_sidecar_indices,
    subtitle_entries as _subtitle_entries,
    subtitle_entry as _subtitle_entry,
)
from .rules_preview_video import (
    build_target_video_preview as _build_target_video_preview,
    build_video_preview as _build_video_preview,
    even_width_for_height as _even_width_for_height,
)
from ..rules.move_rules import planned_target_dir
from ..rules.audio_plan import compute_audio_track_plan
from .rules_preview_context import build_sdr_hdr_preview, resolve_preview_pipeline, sdr_hdr_output_pending


def _preview_option(explicit, options, key, fallback):
    return _safe_bool(options.get(key, fallback), fallback) if explicit is None else explicit


def _preview_dynamic_hdr(media, pipeline_ctx, options, container, *, strip_only, sdr_hdr_applied):
    pipeline = str(_value(pipeline_ctx["pipeline"]))
    generate_dv81, dv81_reason = dv81_generation_plan(
        media, codec=pipeline_ctx["source_codec" if strip_only else "target_codec"], container=container,
        options={**options, "_sdr_hdr_applied": sdr_hdr_applied},
    )
    generate_hdr10plus = bool(pipeline_ctx.get("generate_hdr10plus"))
    if generate_dv81 and generate_hdr10plus and pipeline == "hdrplus":
        pipeline = "standard"
    if (
        sdr_hdr_applied and pipeline == "standard"
        and pipeline_ctx["target_codec"] == "h265"
        and pipeline_ctx.get("effective_hdr10plus_generator_enabled")
        and pipeline_ctx.get("hdr10plus_generator_available")
    ):
        generate_hdr10plus = True
    return pipeline, generate_hdr10plus, generate_dv81, dv81_reason


def _pending_dynamic_hdr(media, pipeline_ctx, options, container, *, strip_only, sdr_hdr_preview, already_planned):
    if not sdr_hdr_output_pending(media, pipeline_ctx["target_codec"], sdr_hdr_preview, strip_only=strip_only):
        return False, False
    _, hdr10plus, dv81, _ = _preview_dynamic_hdr(
        media, pipeline_ctx, options, container, strip_only=False, sdr_hdr_applied=True,
    )
    return hdr10plus and not already_planned[0], dv81 and not already_planned[1]


def build_rules_preview(
    file_path: str,
    *,
    codec: str = "h265",
    file_override: dict[str, Any] | None = None,
    planned_target=None,
    subtitle_rules: dict[str, Any] | None = None,
    tools: ToolPaths | None = None,
    media_info=None,
    global_strip_only: bool = False,
    global_preserve_dv: bool | None = None,
    global_preserve_hdrplus: bool | None = None,
    default_crf: int = 23,
    default_preset: str = "medium",
    default_scale_mode: str = "original",
    default_encoder_options: dict[str, Any] | None = None,
    autocrop_enabled: bool = False,
    standard_container: str = "mkv",
    dv_container: str = "mp4",
    hdr10plus_generator_enabled: bool | None = None,
    hdr10plus_generator_available: bool | None = None,
    audio_rate_probe=None,
) -> dict[str, Any]:
    """Reine Preview aus Analyse- und Regelbausteinen; keine Worker-/FFmpeg-Ausführung."""
    ov = normalize_override_dict(file_override)
    target = planned_target_dir(planned_target)
    move = {"planned_target": target, "available": bool(target), "status": "planned" if target else "not_present"}
    if is_move_only(ov):
        return {
            "file_path": file_path, "codec": codec, "pipeline": "move_only",
            "target_container": Path(file_path).suffix.lstrip(".").lower(),
            "analysis_source": "Nur verschieben", "overrides": ov, "move": move,
        }
    resolved_tools = tools or get_tool_paths()
    mi = media_info if media_info is not None else analyze_media(file_path, resolved_tools)
    strip_only = effective_strip_only(global_strip_only, ov)
    processing_override = {**ov, "processing_mode": "strip_only"} if global_strip_only else ov
    base_encoder_options = dict(default_encoder_options or {})
    global_preserve_dv = _preview_option(global_preserve_dv, base_encoder_options, "preserve_dv", True)
    global_preserve_hdrplus = _preview_option(global_preserve_hdrplus, base_encoder_options, "preserve_hdrplus", True)
    hdr10plus_generator_enabled = _preview_option(
        hdr10plus_generator_enabled, base_encoder_options, "hdr10plus_generator_enabled", False,
    )
    hdr10plus_generator_available = _preview_option(
        hdr10plus_generator_available, base_encoder_options, "_hdr10plus_generator_available", False,
    )
    encoder_settings = effective_encoder_settings(
        default_codec=codec,
        default_crf=int(default_crf),
        default_preset=str(default_preset or "medium"),
        default_scale_mode=str(default_scale_mode or "original"),
        default_encoder_options=base_encoder_options,
        file_override=ov,
    )
    effective_options = dict(encoder_settings.get("encoder_options") or {})
    sdr_hdr_preview = build_sdr_hdr_preview(mi, effective_options,
        str(encoder_settings["codec"]), strip_only=strip_only)
    target_video = _build_target_video_preview(
        mi, processing_override, encoder_settings, autocrop_enabled=autocrop_enabled,
    )
    pipeline_ctx = resolve_preview_pipeline(
        mi, processing_override, encoder_settings,
        global_preserve_dv=global_preserve_dv, global_preserve_hdrplus=global_preserve_hdrplus,
        standard_container=standard_container, dv_container=dv_container,
        hdr10plus_generator_enabled=hdr10plus_generator_enabled,
        hdr10plus_generator_available=hdr10plus_generator_available,
    )
    container = str(_value(pipeline_ctx["container"]))
    pipeline, generate_hdr10plus, generate_dv81, dv81_reason = _preview_dynamic_hdr(
        mi, pipeline_ctx, effective_options, container,
        strip_only=strip_only, sdr_hdr_applied=sdr_hdr_preview["sdr_hdr_applied"],
    )
    pending_hdr10plus, pending_dv81 = _pending_dynamic_hdr(
        mi, pipeline_ctx, effective_options, container, strip_only=strip_only, sdr_hdr_preview=sdr_hdr_preview,
        already_planned=(generate_hdr10plus, generate_dv81),
    )
    audio_exclusions = {}
    audio_plan = compute_audio_track_plan(mi.audio_streams, ov, container, explain_selection=True,
                                          excluded_reasons=audio_exclusions)
    rate_plan, rate_error = {}, ""
    if not strip_only:
        try:
            estimate_audio = audio_rate_probe or partial(
                estimate_audio_bitrates, getattr(resolved_tools, "ffprobe", ""),
            )
            rate_plan = plan_video_rate(mi, ov, container, encoder_settings["codec"], effective_options, pipeline=pipeline,
                                        estimate_audio=estimate_audio, audio_plan=audio_plan)
        except ValueError as exc:
            rate_error = str(exc)

    return {
        "file_path": file_path,
        "codec": codec,
        "strip_only": strip_only,
        "video": _build_video_preview(mi),
        "source_playback": source_playback_details(file_path, mi),
        "analysis_source": getattr(mi, "analysis_source", "Unbekannt"),
        "analysis_warnings": list(getattr(mi, "analysis_warnings", []) or []),
        "pipeline": pipeline,
        "target_container": container,
        "target_codec": pipeline_ctx["target_codec"],
        "dv_preserved": bool(mi.has_dv) if strip_only else pipeline in {"dv", "av1_dv"},
        "hdr10plus_preserved": bool(mi.has_hdrplus) if strip_only else bool(
            mi.has_hdrplus and pipeline_ctx.get("effective_preserve_hdrplus")
            and pipeline in {"dv", "hdrplus", "av1_hdrplus"}
        ),
        "effective_preserve_dv": bool(pipeline_ctx.get("effective_preserve_dv")),
        "effective_preserve_hdrplus": bool(pipeline_ctx.get("effective_preserve_hdrplus")),
        "per_file_generate_hdr10plus": pipeline_ctx.get("per_file_generate_hdr10plus"),
        "effective_hdr10plus_generator_enabled": bool(
            pipeline_ctx.get("effective_hdr10plus_generator_enabled")
        ),
        "hdr10plus_generator_available": bool(
            pipeline_ctx.get("hdr10plus_generator_available")
        ),
        "generate_hdr10plus": generate_hdr10plus,
        "hdr10plus_pending_sdr_hdr": pending_hdr10plus,
        "hdr10plus_profile": "B" if str(effective_options.get("hdr10plus_profile", "")).strip().upper() == "B" else "A",
        "generate_dv81": generate_dv81,
        "dv81_pending_sdr_hdr": pending_dv81,
        "dv81_generation_reason": dv81_reason,
        **sdr_hdr_preview,
        "hdr10plus_generation_code": pipeline_ctx.get("hdr10plus_generation_code"),
        "hdr10plus_generation_reason": pipeline_ctx.get("hdr10plus_generation_reason"),
        "source_codec": str(pipeline_ctx.get("source_codec") or ""),
        "should_archive": bool(pipeline_ctx.get("should_archive")),
        "archive_reason": pipeline_ctx.get("archive_reason"),
        "ignored_hdr": [] if strip_only else list(pipeline_ctx.get("ignored_hdr") or []),
        "capability_warnings": list(pipeline_ctx.get("capability_warnings") or []),
        "policy_infos": list(pipeline_ctx.get("policy_infos") or []),
        "video_rate_details": video_rate_description(rate_plan),
        "video_rate_plan": rate_plan,
        "video_rate_error": rate_error,
        "audio": _build_audio_preview(mi, ov, container, audio_plan=audio_plan, excluded_reasons=audio_exclusions),
        "subtitles": _build_subtitle_preview(mi, processing_override, subtitle_rules, pipeline, container,
                                            audio_plan=audio_plan),
        "encoder": encoder_settings,
        "target_video": target_video,
        "overrides": ov,
        "move": move,
    }
