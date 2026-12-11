from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core.lang_codes import canonical_lang
from ..core.media_metadata import normalize_video_codec
from .converter_utils import _parse_crop
from .hdr10_color import source_has_hdr10_base
from .media_contract_types import ExpectedAudioTrack, ExpectedMediaContract, ExpectedSubtitleTrack
from ..rules.subtitle_storage import mkv_internal_subtitle_streams
from ..rules.audio_plan import output_default_for_decision
from .audio_metadata_args import audio_output_title, audio_output_forced


def _build_audio_tracks(media_info, file_override, container, *, audio_planner, audio_codec_family, audio_plan):
    if audio_plan is None:
        audio_plan = audio_planner(
            audio_streams=list(getattr(media_info, "audio_streams", []) or []),
            file_override=file_override,
            container=container,
        )
    return tuple(
        ExpectedAudioTrack(
            codec=audio_codec_family(decision.target_codec),
            channels=max(0, int(decision.target_channels or 0)),
            language=canonical_lang(getattr(decision.stream, "language", None)),
            default=output_default_for_decision(decision),
            title=audio_output_title(decision),
            # Matroska represents forced audio; MP4's forced timed-text flag
            # does not establish an equivalent audio disposition.
            forced=(audio_output_forced(decision) if str(container).lower() == "mkv" else None),
            duration_s=getattr(decision.stream, "duration_s", None),
        )
        for decision in audio_plan
    )


def _internal_subtitles(
    media_info,
    file_override,
    container,
    strip_only,
    subtitle_rules,
    *,
    subtitle_planner,
    mp4_storage_planner,
    externalized_subtitle_stream_indices=(),
    audio_plan=None,
):
    plan = subtitle_planner(
        list(getattr(media_info, "subtitle_streams", []) or []),
        audio_streams=list(getattr(media_info, "audio_streams", []) or []),
        file_override=file_override,
        subtitle_rules=subtitle_rules,
        container_copy_supported=True,
        media_duration_s=getattr(media_info, "duration_s", None),
        audio_plan=audio_plan, container=container,
    )
    excluded = {int(index) for index in (externalized_subtitle_stream_indices or ())}
    target_container = str(container or "").lower()
    if target_container == "mp4":
        return [
            stream for stream in list(
                mp4_storage_planner(
                    plan,
                    subtitle_rules=subtitle_rules,
                    preserve_burn_candidate=bool(strip_only),
                ).internal_streams
            )
            if int(stream.index) not in excluded
        ]
    if not strip_only:
        return mkv_internal_subtitle_streams(plan.keep_streams, subtitle_rules=subtitle_rules, excluded_indices=excluded,
            keep_forced=bool((file_override or {}).get("_autocrop_keep_forced")))

    candidates = ([plan.burn_sub] if plan.burn_sub is not None else []) + list(plan.keep_streams)
    seen: set[int] = set()
    streams = []
    for stream in candidates:
        index = int(stream.index)
        if index not in seen:
            seen.add(index)
            streams.append(stream)
    return mkv_internal_subtitle_streams(streams, subtitle_rules=subtitle_rules, excluded_indices=excluded)


def _build_subtitle_tracks(
    media_info,
    file_override,
    container,
    strip_only,
    subtitle_rules,
    *,
    subtitle_planner,
    mp4_storage_planner,
    subtitle_codec_family,
    externalized_subtitle_stream_indices=(),
    audio_plan=None,
):
    target_container = str(container or "").lower()
    streams = _internal_subtitles(
        media_info,
        file_override,
        container,
        strip_only,
        subtitle_rules,
        subtitle_planner=subtitle_planner,
        mp4_storage_planner=mp4_storage_planner,
        externalized_subtitle_stream_indices=externalized_subtitle_stream_indices,
        audio_plan=audio_plan,
    )
    return tuple(
        ExpectedSubtitleTrack(
            codec=(
                "mov_text"
                if target_container == "mp4"
                else (
                    "subrip"
                    if str(getattr(stream, "codec", "") or "").strip().lower() in {"mov_text", "tx3g"}
                    else subtitle_codec_family(getattr(stream, "codec", ""))
                )
            ),
            language=canonical_lang(getattr(stream, "language", None)),
            forced=bool(getattr(stream, "forced", False)),
            default=bool(getattr(stream, "default", False)),
        )
        for stream in streams
    )


def _expected_dimensions(media_info, strip_only: bool, scale_mode: str | None, crop_filter: str | None):
    primary = getattr(media_info, "primary_video", None)
    source_width = int(getattr(primary, "width", 0) or 0)
    source_height = int(getattr(primary, "height", 0) or 0)
    crop = _parse_crop(crop_filter)
    mode = str(scale_mode or "original").strip().lower()

    if strip_only:
        return source_width or None, source_height or None
    if mode == "1080p_fit":
        from ..core.rules_preview_video import fit_full_hd
        width, height = (int(crop[0]), int(crop[1])) if crop else (source_width, source_height)
        return fit_full_hd(width, height) if width and height else (None, None)
    if mode in {"1080p", "720p", "480p", "4k"}:
        target_height = {"1080p": 1080, "720p": 720, "480p": 480, "4k": 2160}[mode]
        effective_height = int(crop[1]) if crop is not None else source_height
        return None, min(target_height, effective_height) if effective_height > 0 else target_height
    if mode in {"", "original", "originale auflösung", "originalauflösung"}:
        if crop is not None:
            return int(crop[0]), int(crop[1])
        return source_width or None, source_height or None
    return None, None


def _video_requirements(
    media_info,
    *,
    pipeline: str,
    strip_only: bool,
    target_codec: str,
    effective_preserve_hdrplus: bool,
    generate_hdr10plus: bool = False,
    force_hdr_output: bool = False,
):
    primary = getattr(media_info, "primary_video", None)
    source_has_dv = bool(getattr(media_info, "has_dv", False))
    source_has_hdr10plus = bool(
        getattr(media_info, "has_hdrplus", False)
        or getattr(media_info, "has_hdr10plus", False)
    )
    if strip_only:
        require_dv = source_has_dv
        require_hdr10plus = source_has_hdr10plus or (target_codec == "hevc" and bool(generate_hdr10plus))
        require_hdr = bool(getattr(media_info, "is_hdr", False)) or require_dv or require_hdr10plus
        source_depth = getattr(primary, "bit_depth", None)
        return require_hdr, require_dv, require_hdr10plus, int(source_depth) if source_depth else None

    pipeline_name = str(getattr(pipeline, "value", pipeline) or "").strip().lower()
    require_dv = pipeline_name in {"dv", "av1_dv"}
    require_hdr10plus = pipeline_name in {"hdrplus", "av1_hdrplus"} or (
        pipeline_name == "dv"
        and (
            (source_has_hdr10plus and bool(effective_preserve_hdrplus))
            or bool(generate_hdr10plus)
        )
    )
    require_hdr = bool(require_dv or require_hdr10plus or force_hdr_output)
    normalized_target = normalize_video_codec(target_codec)
    if not require_hdr and normalized_target in {"hevc", "av1"}:
        require_hdr = source_has_hdr10_base(media_info)
    min_depth = 10 if normalized_target in {"hevc", "av1"} and require_hdr else None
    return require_hdr, require_dv, require_hdr10plus, min_depth


def _profile_major(value) -> int | None:
    if value in (None, "", "Ja"):
        return None
    try:
        return int(str(value).strip().split(".", 1)[0])
    except (TypeError, ValueError):
        return None


def _expected_dv_profile(media_info, *, pipeline: str, strip_only: bool, require_dv: bool) -> int | None:
    if not require_dv:
        return None
    if strip_only:
        return (
            _profile_major(getattr(media_info, "dv_profile_major", None))
            or _profile_major(getattr(media_info, "dv_profile", None))
            or _profile_major(getattr(media_info, "dolby_vision_profile", None))
        )
    pipeline_name = str(getattr(pipeline, "value", pipeline) or "").strip().lower()
    if pipeline_name == "dv":
        # HEVC DV processing normalizes Profile 5/7/8 to Profile 8.x.
        return 8
    if pipeline_name == "av1_dv":
        return 10
    return None


def build_media_contract(
    *,
    media_info,
    file_override: dict | None,
    container: str,
    pipeline: str,
    strip_only: bool,
    effective_codec: str,
    effective_preserve_hdrplus: bool,
    generate_hdr10plus: bool = False,
    force_hdr_output: bool = False,
    subtitle_rules: dict | None = None,
    effective_scale_mode: str | None,
    crop_filter: str | None,
    externalized_subtitle_stream_indices=(),
    audio_planner: Callable[..., Any],
    audio_plan: list | None = None,
    subtitle_planner: Callable[..., Any],
    mp4_storage_planner: Callable[..., Any],
    audio_codec_family: Callable[[str | None], str],
    subtitle_codec_family: Callable[[str | None], str],
) -> ExpectedMediaContract:
    if audio_plan is None:
        audio_plan = audio_planner(
            audio_streams=list(getattr(media_info, "audio_streams", []) or []),
            file_override=file_override, container=container,
        )
    audio_tracks = _build_audio_tracks(
        media_info,
        file_override,
        container,
        audio_planner=audio_planner,
        audio_codec_family=audio_codec_family,
        audio_plan=audio_plan,
    )
    subtitle_tracks = _build_subtitle_tracks(
        media_info,
        file_override,
        container,
        strip_only,
        subtitle_rules,
        subtitle_planner=subtitle_planner,
        mp4_storage_planner=mp4_storage_planner,
        subtitle_codec_family=subtitle_codec_family,
        externalized_subtitle_stream_indices=externalized_subtitle_stream_indices,
        audio_plan=audio_plan,
    )
    primary = getattr(media_info, "primary_video", None)
    source_codec = normalize_video_codec(getattr(primary, "codec", ""))
    target_codec = source_codec if strip_only else normalize_video_codec(effective_codec)
    width, height = _expected_dimensions(media_info, strip_only, effective_scale_mode, crop_filter)
    require_hdr, require_dv, require_hdr10plus, min_depth = _video_requirements(
        media_info,
        pipeline=pipeline,
        strip_only=strip_only,
        target_codec=target_codec,
        effective_preserve_hdrplus=effective_preserve_hdrplus,
        generate_hdr10plus=generate_hdr10plus,
        force_hdr_output=force_hdr_output,
    )
    expected_dv_profile = _expected_dv_profile(
        media_info,
        pipeline=pipeline,
        strip_only=strip_only,
        require_dv=require_dv,
    )
    return ExpectedMediaContract(
        container=str(container or "").lower(),
        video_codec=target_codec,
        video_stream_count=1,
        audio_tracks=audio_tracks,
        subtitle_tracks=subtitle_tracks,
        min_video_bit_depth=min_depth,
        require_hdr=require_hdr,
        require_dolby_vision=require_dv,
        expected_dolby_vision_profile=expected_dv_profile,
        require_hdr10plus=require_hdr10plus,
        expected_width=width,
        expected_height=height,
    )
