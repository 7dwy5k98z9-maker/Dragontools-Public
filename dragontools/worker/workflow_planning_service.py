# -*- coding: utf-8 -*-
from __future__ import annotations

from ..core.codec_utils import normalize_target_codec, SUPPORTED_TARGET_CODECS
from ..core.dv81_generation import dv81_generation_plan
from ..core.encoder_profile_override import effective_encoder_settings
from ..core.file_override_normalization import effective_strip_only
from ..core.hdr10plus_profile_edit import require_hdr10plus_profile_b
from ..core.lang_codes import lang_display
from ..core.quality_target import QualityTargetConfig
from ..core.video_color import HDR10_LIMITED
from ..core.video_rate_control import plan_video_rate, video_rate_description
from ..rules.audio_plan import compute_audio_track_plan, output_default_for_decision
from .media_contract import build_expected_media_contract
from .quality_target_integration import apply_automatic_quality_target
from .hdr10plus_workflow_policy import should_postprocess_generated_hdr10plus
from .workflow_models import WorkflowConfig
from .workflow_override_summary import format_override_summary


def _pipeline_codec(ctx):
    if ctx.strip_only:
        # A remux uses the source video codec for dynamic HDR compatibility.
        primary = getattr(ctx.analysis, "primary_video", None)
        source_codec = normalize_target_codec(getattr(primary, "codec", ""), strict=False)
        if source_codec in SUPPORTED_TARGET_CODECS:
            return source_codec
    return ctx.effective_codec


class WorkflowPlanningService:
    """Erstellt Pipeline-, Encode- und Validierungsplan fuer genau eine Datei."""

    def __init__(
        self,
        *,
        config: WorkflowConfig,
        runtime_state,
        logger,
        pipeline_decision,
        encode_plan,
        standard_pipeline,
        output_paths,
        quality_target=None,
        audio_language_recovery=None,
        audio_rate_probe=None,
        configure_file_runtime=None,
    ) -> None:
        self._config = config
        self._runtime_state = runtime_state
        self._logger = logger
        self._pipeline_decision = pipeline_decision
        self._encode_plan = encode_plan
        self._standard_pipeline = standard_pipeline
        self._output_paths = output_paths
        self._quality_target = quality_target
        self._audio_language_recovery = audio_language_recovery
        self._audio_rate_probe = audio_rate_probe
        self._configure_file_runtime = configure_file_runtime

    def effective_strip_only(self, override: dict) -> bool:
        return effective_strip_only(self._config.strip_only, override)

    def build_plan(self, ctx, override: dict) -> None:
        if ctx.analysis is None:
            raise RuntimeError("Analyse fehlt fuer Workflow-Plan.")
        ctx.strip_only = self.effective_strip_only(override)
        if self._audio_language_recovery is not None:
            ctx.analysis = self._audio_language_recovery.prepare(ctx.analysis, override)

        enc_settings = effective_encoder_settings(
            default_codec=self._config.codec,
            default_crf=self._config.crf,
            default_preset=self._config.preset,
            default_scale_mode=self._config.scale_mode,
            default_encoder_options=self._config.encoder_options,
            file_override=override,
        )
        ctx.effective_codec = enc_settings["codec"]
        ctx.effective_crf = enc_settings["crf"]
        ctx.effective_preset = enc_settings["preset"]
        ctx.effective_scale_mode = enc_settings["scale_mode"]
        ctx.effective_encoder_options = enc_settings["encoder_options"]
        ctx.encoder_profile_label = enc_settings["profile_label"]
        geometry = self._plan_autocrop_policy(ctx, override)
        if getattr(geometry, "preserve_forced", False):
            override = {**override, "imax": True, "_autocrop_keep_forced": True}
            ctx.file_override = override

        selection_codec = _pipeline_codec(ctx)
        pipeline, container = self._pipeline_decision.select_pipeline_context(
            ctx.input_path,
            ctx.analysis,
            override,
            effective_encoder_options=ctx.effective_encoder_options,
            effective_codec=selection_codec,
        )
        selection = getattr(self._pipeline_decision, "last_selection", None) or {}
        ctx.effective_preserve_dv = bool(selection.get("effective_preserve_dv", False))
        ctx.effective_preserve_hdrplus = bool(
            selection.get("effective_preserve_hdrplus", False)
        )
        ctx.generate_hdr10plus = bool(selection.get("generate_hdr10plus", False))
        ctx.generate_hdr10plus_postprocess = False
        dv81_codec = selection.get("source_codec", selection_codec) if ctx.strip_only else selection_codec
        ctx.generate_dv81, _ = dv81_generation_plan(
            ctx.analysis, codec=dv81_codec, container=container, options=ctx.effective_encoder_options,
        )
        ctx.dv81_add_hdr10plus = ctx.generate_dv81 and ctx.generate_hdr10plus
        if ctx.dv81_add_hdr10plus:
            ctx.generate_hdr10plus = False
            if pipeline == "hdrplus":
                pipeline = "standard"
        audio_exclusions = {}
        source_audio = list(getattr(ctx.analysis, "audio_streams", []) or [])
        ctx.audio_plan = compute_audio_track_plan(
            source_audio, override, container,
            explain_selection=True, excluded_reasons=audio_exclusions,
        )
        self._apply_video_rate(ctx, override, container, pipeline)
        geometry = self._plan_quality_target(ctx, pipeline, override, geometry)
        enc_key, q_val, q_label, preset = self._standard_pipeline.logger_start_params(
            encoder_options=ctx.effective_encoder_options,
            crf=ctx.effective_crf,
            preset=ctx.effective_preset,
        )
        self._logger.file_start(
            idx=self._runtime_state.current_idx,
            total=self._runtime_state.total_count,
            path=ctx.input_path,
            codec=ctx.effective_codec or self._config.codec,
            crf=q_val,
            preset=preset,
            encoder=enc_key,
            q_label=q_label,
            encoder_options=ctx.effective_encoder_options or self._config.encoder_options,
        )
        override_summary = format_override_summary(override, ctx.encoder_profile_label)
        if override_summary:
            self._logger.info(f"Per-Datei-Override: {override_summary}")
        pipeline_log_name = (
            "dv+hdr10+"
            if pipeline == "dv"
            and (
                ctx.generate_hdr10plus
                or (bool(getattr(ctx.analysis, "has_hdrplus", False)) and ctx.effective_preserve_hdrplus)
            )
            else "hdr10+-generated"
            if pipeline == "hdrplus" and ctx.generate_hdr10plus
            else pipeline
        )
        self._logger.pipeline(
            pipeline_log_name, container, ctx.analysis.has_dv, ctx.analysis.has_hdrplus
        )
        if ctx.strip_only and not self._config.strip_only:
            self._logger.info("Per-Datei-Modus: Nur remuxen (Strip-Only) aktiv.")
        self._log_audio_selection(ctx.audio_plan, source_audio, audio_exclusions)

        base_dir, output_path = self._output_paths.resolve_output_path(
            ctx.input_path, container, codec=selection_codec
        )
        ctx.pipeline = pipeline
        ctx.container = container
        ctx.base_dir = base_dir
        ctx.output_path = output_path

        if not ctx.strip_only:
            self._prepare_file_encode(ctx, override, geometry)

        self._plan_dynamic_metadata(ctx, selection, dv81_codec)
        self.refresh_media_contract(
            ctx,
            override,
            crop_filter=getattr(ctx.plan, "crop", None) if ctx.plan is not None else None,
        )

    def _prepare_file_encode(self, ctx, override, geometry):
        if self._configure_file_runtime is not None:
            effective_media = self._configure_file_runtime(ctx.analysis, ctx.effective_codec, ctx.effective_encoder_options)
            if effective_media is not None:
                ctx.analysis = effective_media
        ctx.plan = self._encode_plan.prepare_encode_plan(
            ctx.input_path, ctx.output_path, ctx.analysis, ctx.pipeline, ctx.container, override,
            encoder_options=ctx.effective_encoder_options, scale_mode=ctx.effective_scale_mode,
            codec=ctx.effective_codec, geometry=geometry, audio_plan=ctx.audio_plan,
        )
        planned_options = getattr(ctx.plan, "encoder_options", None)
        if planned_options is not None:
            ctx.effective_encoder_options = dict(planned_options)

    def _log_audio_selection(self, plan, streams, exclusions):
        kept_indices = {decision.stream.index for decision in plan}
        for decision in plan:
            index = decision.stream.index
            if output_default_for_decision(decision):
                self._logger.info(f"Standard-Tonspur #{index} ({lang_display(decision.stream.language or 'und')}).")
            if decision.selection_note:
                self._logger.info(f"Tonspur #{index}: {decision.selection_note}")
        for stream in streams:
            if stream.index not in kept_indices and (reason := exclusions.get(stream.index)):
                self._logger.info(f"Tonspur #{stream.index} ({lang_display(stream.language or 'und')}) entfällt. {reason}")

    def _plan_dynamic_metadata(self, ctx, selection, dv81_codec):
        ctx.generate_hdr10plus_postprocess = should_postprocess_generated_hdr10plus(
            selection=selection, strip_only=ctx.strip_only, pipeline=ctx.pipeline,
            codec=ctx.effective_codec, encoder_options=ctx.effective_encoder_options,
            generate_hdr10plus=ctx.generate_hdr10plus,
            source_codec=selection.get("source_codec"),
        )
        ctx.generate_dv81, dv81_reason = dv81_generation_plan(
            ctx.analysis, codec=dv81_codec, container=ctx.container, options=ctx.effective_encoder_options,
        )
        log_hdr = getattr(self._logger, "info_short", self._logger.info)
        if ctx.generate_dv81:
            ctx.dv81_add_hdr10plus |= ctx.generate_hdr10plus_postprocess
            ctx.generate_hdr10plus_postprocess = False
            log_hdr("Dolby Vision 8.1 wird nach dem Remux der fertigen HEVC-Ausgabe erzeugt.")
        elif dv81_reason:
            self._logger.info(f"Dolby Vision 8.1 übersprungen. {dv81_reason}")
        if ctx.generate_hdr10plus_postprocess and not ctx.strip_only:
            self._logger.info("HDR10+: SDR→HDR-Ausgabe erhält nach dem Encode generierte dynamische Metadaten.")
        if ctx.generate_hdr10plus or ctx.generate_hdr10plus_postprocess or ctx.dv81_add_hdr10plus:
            profile = "B" if str(ctx.effective_encoder_options.get("hdr10plus_profile", "")).strip().upper() == "B" else "A"
            if profile == "B" and "_hdr10plus_generator_version" in ctx.effective_encoder_options:
                require_hdr10plus_profile_b(ctx.effective_encoder_options["_hdr10plus_generator_version"])
            log_hdr(f"HDR10+ Profil {profile} wird aus der fertigen PQ-Ausgabe erzeugt.")

    def _apply_video_rate(self, ctx, override, container, pipeline):
        if ctx.strip_only:
            return
        options = ctx.effective_encoder_options
        plan = plan_video_rate(ctx.analysis, override, container, ctx.effective_codec, options, pipeline=pipeline,
                               estimate_audio=self._audio_rate_probe, audio_plan=ctx.audio_plan)
        if average := plan.get("average_kbps"):
            options["_target_video_kbps"] = average
        for line in video_rate_description(plan):
            self._logger.info(line)

    def _plan_autocrop_policy(self, ctx, override):
        options = ctx.effective_encoder_options
        policy = options.get("autocrop_disagreement", "protect")
        if ctx.strip_only or (not override.get("_autocrop_choice")
                and (policy == "protect" or options.get("autocrop_mode") not in {"multi", "statistical"})):
            return None
        return self._encode_plan.prepare_geometry(
            ctx.input_path, ctx.analysis, "standard", override,
            encoder_options=options, scale_mode=ctx.effective_scale_mode,
        )

    def _plan_quality_target(self, ctx, pipeline, override, geometry=None):
        options = ctx.effective_encoder_options
        if (geometry is None and self._quality_target is not None and not ctx.strip_only and not options.get("_target_video_kbps")
                and QualityTargetConfig.from_encoder_options(options).enabled):
            geometry = self._encode_plan.prepare_geometry(
                ctx.input_path, ctx.analysis, pipeline, override,
                encoder_options=options, scale_mode=ctx.effective_scale_mode,
            )
        apply_automatic_quality_target(ctx, self._quality_target, geometry=geometry)
        return geometry

    def refresh_media_contract(
        self,
        ctx,
        override: dict,
        *,
        crop_filter: str | None,
        externalized_subtitle_stream_indices=(),
    ) -> None:
        """Baut den finalen Medienvertrag mit dem tatsächlich wirksamen Crop neu.

        Im DV-Pfad kann der RPU-Level-5-Abgleich den vor dem Encode ermittelten
        AutoCrop noch ersetzen oder entfernen. Der Verifier muss deshalb den
        finalen Crop kennen, insbesondere bei der Downscale-only-Policy.
        """
        from dataclasses import replace

        ctx.expected_media_contract = build_expected_media_contract(
            media_info=ctx.analysis,
            file_override=override,
            container=ctx.container,
            pipeline=ctx.pipeline,
            strip_only=ctx.strip_only,
            effective_codec=ctx.effective_codec or self._config.codec,
            effective_preserve_hdrplus=ctx.effective_preserve_hdrplus,
            generate_hdr10plus=bool(
                ctx.generate_hdr10plus or getattr(ctx, "generate_hdr10plus_postprocess", False)
            ),
            force_hdr_output=bool((ctx.effective_encoder_options or {}).get("_sdr_hdr_applied", False)),
            subtitle_rules=self._config.subtitle_rules,
            effective_scale_mode=ctx.effective_scale_mode,
            crop_filter=crop_filter,
            externalized_subtitle_stream_indices=externalized_subtitle_stream_indices,
            audio_plan=getattr(ctx, "audio_plan", None),
        )
        color_options = ctx.effective_encoder_options or {}
        expected_color = HDR10_LIMITED if color_options.get("_sdr_hdr_applied") else color_options.get("_sdr_color_output")
        if expected_color is not None and not ctx.strip_only:
            ctx.expected_media_contract = replace(ctx.expected_media_contract, expected_color=expected_color)
