# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import replace

from ..core.models import Pipeline
from .workflow_models import PipelineExecutionRequest, PipelineExecutionResult


class WorkflowPipelineExecutor:
    """Waehlt die fachliche Pipeline und fuehrt sie ueber einen stabilen Vertrag aus."""

    def __init__(
        self,
        *,
        standard_pipeline,
        strip_runner,
        dv_pipeline,
        hdrplus_pipeline,
        temp_state,
        av1_dv_pipeline=None,
        av1_hdrplus_pipeline=None,
    ) -> None:
        self._standard_pipeline = standard_pipeline
        self._strip_runner = strip_runner
        self._dv_pipeline = dv_pipeline
        self._hdrplus_pipeline = hdrplus_pipeline
        self._av1_dv_pipeline = av1_dv_pipeline
        self._av1_hdrplus_pipeline = av1_hdrplus_pipeline
        self._temp_state = temp_state

    def execute(self, request: PipelineExecutionRequest) -> PipelineExecutionResult:
        self._temp_state.reset_diagnostics()
        if request.strip_only:
            result = self._execute_strip(request)
            return self._maybe_generate_hdr10plus(request, result)

        try:
            pipeline = Pipeline(request.pipeline)
        except (ValueError, TypeError):
            return PipelineExecutionResult(
                success=False,
                failure_stage="Pipeline-Auswahl",
                failure_reason=f"Unbekannte Pipeline: {request.pipeline!r}.",
            )

        if pipeline == Pipeline.DV:
            return self._dv_pipeline.execute(request)
        if pipeline == Pipeline.HDRPLUS:
            return self._hdrplus_pipeline.execute(request)
        if pipeline == Pipeline.AV1_DV:
            if self._av1_dv_pipeline is None:
                return PipelineExecutionResult(success=False, failure_stage="AV1-DV10", failure_reason="AV1-DV10-Pipeline ist nicht verdrahtet.")
            return self._av1_dv_pipeline.execute(request)
        if pipeline == Pipeline.AV1_HDRPLUS:
            if self._av1_hdrplus_pipeline is None:
                return PipelineExecutionResult(success=False, failure_stage="AV1-HDR10+", failure_reason="AV1-HDR10+-Pipeline ist nicht verdrahtet.")
            return self._av1_hdrplus_pipeline.execute(request)
        result = self._standard_pipeline.execute(request)
        return self._maybe_generate_hdr10plus(request, result)

    def _maybe_generate_hdr10plus(
        self, request: PipelineExecutionRequest, result: PipelineExecutionResult
    ) -> PipelineExecutionResult:
        if not result.success or not bool(request.generate_hdr10plus_postprocess):
            return result
        postprocess = getattr(self._hdrplus_pipeline, "generate_and_inject_existing_output", None)
        if not callable(postprocess):
            return PipelineExecutionResult(
                success=False,
                sidecar_paths=result.sidecar_paths,
                failure_stage="HDR10+-Postprozess",
                failure_reason="HDR10+-Postprozess ist nicht verdrahtet.",
                preserve_failed_output=True,
            )
        try:
            generated = postprocess(request, sidecar_paths=result.sidecar_paths)
            if result.externalized_subtitle_stream_indices:
                generated = replace(
                    generated, externalized_subtitle_stream_indices=result.externalized_subtitle_stream_indices,
                )
            return generated
        except Exception as exc:
            # The base encode/remux has already succeeded.  An unexpected
            # metadata post-step exception must fail closed without destroying
            # that usable candidate during generic workflow cleanup.
            return PipelineExecutionResult(
                success=False,
                sidecar_paths=result.sidecar_paths,
                failure_stage="HDR10+-Postprozess",
                failure_reason=f"HDR10+-Postprozess unerwartet fehlgeschlagen: {exc}",
                preserve_failed_output=True,
            )

    def _execute_strip(self, request: PipelineExecutionRequest) -> PipelineExecutionResult:
        ok = bool(
            self._strip_runner(
                request.input_path,
                request.output_path,
                request.media_info,
                request.override,
                request.container,
            )
        )
        if ok:
            owner = getattr(self._strip_runner, "__self__", None)
            sidecars = tuple(getattr(owner, "last_sidecar_paths", ()) or ())
            externalized = tuple(getattr(owner, "last_externalized_subtitle_stream_indices", ()) or ())
            return PipelineExecutionResult.succeeded(
                sidecar_paths=sidecars,
                externalized_subtitle_stream_indices=externalized,
            )
        owner = getattr(self._strip_runner, "__self__", None)
        preserve = bool(getattr(owner, "last_preserve_failed_output", False))
        return PipelineExecutionResult(
            success=False,
            sidecar_paths=tuple(getattr(owner, "last_sidecar_paths", ()) or ()),
            preserve_failed_output=preserve,
            failure_reason=getattr(owner, "last_failure_reason", "") or self._temp_state.failure_reason,
            failure_stage="Untertitel-Export" if preserve else (self._temp_state.failure_stage or "Strip-Only"),
            tool_output=self._temp_state.stderr,
            tool=self._temp_state.last_tool,
            command=self._temp_state.last_command,
        )
