# -*- coding: utf-8 -*-
from __future__ import annotations

from copy import deepcopy

from .encode_geometry_plan import EncodeGeometry, detect_encode_imax, detect_encode_crop
from .autocrop_review import AutoCropReviewRequired, majority_crop, source_stamp
from .crop_geometry import CropRect, normalize_crop_filter
from .encode_plan import EncodePlan
from .encoder_args import _scale
from .encode_color_plan import build_encode_color_filters, _is_dv5_source
from .comfyui_hdr_geometry import plan_comfyui_geometry, plan_hdr_text_overlay
from ..core.comfyui_hdr_resolution import PERFORMANCE
from .converter_audio_args import build_planned_audio_args
from ..core.models import TargetCodec
from ..rules.audio_plan import AudioTrackDecision, audio_input_args_for_plan
from ..rules.subtitle_rules import TEXT_SUBTITLE_CODECS


class EncodePlanService:
    """Erzeugt den Encode-Plan für Standard-, DV- und HDR+-Pipelines."""

    def __init__(
        self,
        *,
        codec: str = TargetCodec.H265,
        encoder_options: dict,
        scale_mode: str,
        detect_imax_auto,
        detect_crop,
        probe_duration_ms,
        stream_args_helper,
        log,
        logger,
        allow_crop_review=None,
    ) -> None:
        self._codec = codec
        self._encoder_options = deepcopy(encoder_options)
        self._scale_mode = scale_mode
        self._detect_imax_auto = detect_imax_auto
        self._detect_crop = detect_crop
        self._probe_duration_ms = probe_duration_ms
        self._stream_args = stream_args_helper
        self._log = log
        self._logger = logger
        self._allow_crop_review = allow_crop_review or (lambda: False)

    def prepare_geometry(
        self, input_path, media_info, pipeline, file_override, *,
        encoder_options: dict | None = None, scale_mode: str | None = None,
    ) -> EncodeGeometry:
        options = self._encoder_options if encoder_options is None else encoder_options
        scale = _scale(scale_mode or self._scale_mode)
        choice = file_override.get("_autocrop_choice")
        stamp = file_override.get("_autocrop_stamp")
        if choice and stamp and tuple(stamp) != source_stamp(input_path):
            self._log("Auto-Crop: Quelle seit der Freigabe geändert. Neue Messung.", "warn")
            file_override.pop("_autocrop_choice", None)
            file_override.pop("_autocrop_stamp", None)
            choice = None
        if choice:
            video = media_info.primary_video
            crop = normalize_crop_filter(choice, source_width=video.width, source_height=video.height) if choice.startswith("crop=") else None
            return EncodeGeometry(crop=crop, scale=scale, preserve_forced=choice == "imax")
        imax, src_width, src_height, duration_s = detect_encode_imax(
            input_path, media_info, file_override, options,
            detect_imax_auto=self._detect_imax_auto,
            probe_duration_ms=self._probe_duration_ms, log=self._log)
        policy = options.get("autocrop_disagreement")
        auto_imax = False

        def choose(samples, width, height):
            nonlocal auto_imax
            if policy == "manual":
                raise AutoCropReviewRequired(input_path, width, height, samples)
            if policy == "imax":
                auto_imax = True
                self._log("🎬 Abweichende Auto-Crop-Messpunkte: IMAX aktiviert.", "info")
                return CropRect(width, height, 0, 0)
            return majority_crop(samples, width, height)

        crop = detect_encode_crop(
            input_path, pipeline, options,
            imax=imax, src_width=src_width, src_height=src_height,
            detected_duration_s=duration_s, detect_crop=self._detect_crop,
            probe_duration_ms=self._probe_duration_ms, log=self._log, logger=self._logger,
            on_disagreement=choose if policy in {"majority", "imax"} or
                (policy == "manual" and self._allow_crop_review()) else None)
        return EncodeGeometry(crop=crop, scale=scale, preserve_forced=auto_imax)

    def prepare_encode_plan(
        self,
        input_path: str,
        output_path: str,
        media_info,
        pipeline: str,
        container: str,
        file_override: dict,
        *,
        encoder_options: dict | None = None,
        scale_mode: str | None = None,
        codec: str | None = None,
        geometry: EncodeGeometry | None = None,
        audio_plan: list[AudioTrackDecision] | None = None,
    ) -> EncodePlan:
        active_options = deepcopy(self._encoder_options if encoder_options is None else encoder_options)
        active_codec = codec or self._codec
        file_override = deepcopy(file_override)
        if geometry is None:
            geometry = self.prepare_geometry(
                input_path, media_info, pipeline, file_override,
                encoder_options=active_options, scale_mode=scale_mode,
            )

        sub_options = {"audio_plan": audio_plan} if audio_plan is not None else {}
        burn_sub_or_vf, sn = self._stream_args.sub_args(input_path, media_info, file_override, container, **sub_options)

        color_pre_filter, color_post_filters = build_encode_color_filters(
            media_info, pipeline, active_codec, active_options, logger=self._logger, log=self._log)

        comfyui_geometry = _plan_comfyui(media_info, geometry, scale_mode or self._scale_mode, active_options)
        decoder_burn = burn_sub_or_vf
        if _post_hdr_burn(comfyui_geometry, burn_sub_or_vf):
            codec = str(burn_sub_or_vf.codec or "").lower()
            if codec not in TEXT_SUBTITLE_CODECS:
                raise ValueError("Für eingebrannte Bilduntertitel ist der HDR-Modus Performance erforderlich. "
                                 "Andere HDR-Modi können die Bilduntertitel als separate Spur übernehmen.")
            subtitle_filter, preserve_ass = self._stream_args.prepare_text_burn(input_path, output_path, burn_sub_or_vf)
            comfyui_geometry = plan_hdr_text_overlay(comfyui_geometry, subtitle_filter, preserve_ass, geometry.crop)
            decoder_burn = None
        filters = (geometry.crop, comfyui_geometry.pre_scale) if comfyui_geometry else geometry.filters
        pre_filters = [value for value in (color_pre_filter, *filters) if value]
        vf_args = self._stream_args.build_vf_args(
            input_path, output_path, media_info, decoder_burn, pre_filters,
            post_filters=color_post_filters,
        )
        if audio_plan is None:
            audio_args = self._stream_args.audio_args(media_info, file_override, container)
            audio_input_args = self._stream_args.audio_input_args(media_info, file_override, container)
        else:
            audio_args = build_planned_audio_args(self._logger, audio_plan)
            audio_input_args = audio_input_args_for_plan(audio_plan)

        # Preserve the explicit per-file compatibility handoff while keeping
        # defaults untouched and the completed plan independent of its caller.
        if encoder_options is not None:
            encoder_options["_sdr_hdr_applied"] = active_options["_sdr_hdr_applied"]
            if active_options.get("_sdr_hdr_applied"):
                encoder_options["_force_10bit"] = True

        return EncodePlan(
            crop=geometry.crop,
            burn_sub_or_vf=burn_sub_or_vf,
            sn=sn,
            vf_args=vf_args,
            audio_args=audio_args,
            audio_input_args=audio_input_args,
            encoder_options=deepcopy(active_options),
            comfyui_geometry=comfyui_geometry,
        )


def _plan_comfyui(media_info, geometry, scale_mode, options):
    if options.get("_sdr_hdr_applied") and str(options.get("sdr_hdr_backend")).strip().casefold() == "comfyui":
        return plan_comfyui_geometry(media_info.primary_video, geometry, scale_mode, options)
    return None


def _post_hdr_burn(geometry, burn_sub):
    return geometry is not None and geometry.mode != PERFORMANCE and burn_sub and not isinstance(burn_sub, list)
