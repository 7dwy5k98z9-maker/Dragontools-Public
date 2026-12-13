# -*- coding: utf-8 -*-
from __future__ import annotations

from types import SimpleNamespace
from copy import deepcopy
from dataclasses import replace

from PyQt6.QtCore import QObject, pyqtSignal

from ..core.logger import create_worker_logger
from ..core.parallel_settings import DEFAULT_DV_POSTPROCESS_JOBS, clamp_parallel_jobs
from ..core.settings_access import worker_settings_snapshot
from .converter_config import ConverterConfig
from .converter_thread import ConverterThread
from .parallel_child_result_coordinator import ParallelChildResultCoordinator
from .parallel_converter_compat import ParallelConverterCompatibilityMixin
from .parallel_converter_control import ParallelConverterControlMixin
from .parallel_converter_shutdown import ParallelConverterShutdownMixin
from .parallel_file_control import ParallelFileControlMixin
from .parallel_converter_lifecycle import ParallelConverterLifecycleMixin
from .parallel_converter_queue import ParallelConverterQueueMixin
from .parallel_converter_state import ParallelQueueState, ParallelResultState, ParallelWorkerRegistry
from .parallel_worker_launcher import ParallelWorkerLauncher
from .dv_postprocess_gate import DVPostprocessGate
from .parallel_queue_coordination import coordinated_change, canonical_owned_input
from .parallel_autocrop_review import ParallelAutoCropReviewMixin
from .worker_contracts import file_override_for_path
from .log_dispatch import dispatch_log


class ParallelConverterThread(
    ParallelAutoCropReviewMixin,
    ParallelConverterCompatibilityMixin,
    ParallelConverterQueueMixin,
    ParallelConverterControlMixin,
    ParallelConverterLifecycleMixin,
    ParallelConverterShutdownMixin,
    ParallelFileControlMixin,
    QObject,
):
    """Qt-facing coordinator for multiple normal ConverterThread instances."""

    progress = pyqtSignal(int)
    file_progress = pyqtSignal(str, int, object)
    file_result = pyqtSignal(str, str, str)
    encode_stage_complete = pyqtSignal(str, str)
    log_line = pyqtSignal(str)
    worker_event = pyqtSignal(object)
    dv_crop_decision_requested = pyqtSignal(object)
    autocrop_reviews_changed = pyqtSignal()
    finished = pyqtSignal()
    file_dispatched = pyqtSignal(str)

    def __init__(
        self,
        files,
        config: ConverterConfig,
        *,
        parallel_jobs: int,
        max_postprocessing_jobs: int = DEFAULT_DV_POSTPROCESS_JOBS,
        parent=None,
    ) -> None:
        super().__init__(parent)
        if not isinstance(config, ConverterConfig):
            raise TypeError("config muss eine ConverterConfig-Instanz sein.")
        config = deepcopy(config)
        self.config = config
        self._queue_state = ParallelQueueState(list(files))
        self._result_state = ParallelResultState()
        self.codec = config.codec
        self.crf = config.crf
        self.preset = config.preset
        self.scale_mode = config.scale_mode
        self.overwrite_original = config.overwrite_original
        self._used_overwrite = False
        self.strip_only = config.strip_only
        self.encoder_options = deepcopy(config.encoder_options or {})
        self.file_overrides = deepcopy(config.file_overrides or {})
        self.subtitle_rules = deepcopy(config.subtitle_rules or {})
        self.tv_path = config.tv_path
        self.anime_path = config.anime_path
        self.filme_path = config.filme_path
        self.parallel_jobs = clamp_parallel_jobs(parallel_jobs, 1)
        self.max_postprocessing_jobs = max(1, int(max_postprocessing_jobs))
        self._dv_postprocess_gate = DVPostprocessGate(self.max_postprocessing_jobs)

        self.abort_requested = False
        self.abort_type = None
        self._paused = False
        self._running = False
        self._replace_service_summary = SimpleNamespace(blocked_move_inputs=set(), archiviert=0)
        self._registry = ParallelWorkerRegistry(
            self._queue_state,
            self._result_state,
            replace_service=self._replace_service_summary,
        )
        self._child_results = ParallelChildResultCoordinator(
            registry=self._registry,
            queue_state=self._queue_state,
            result_state=self._result_state,
        )

        self._logger = create_worker_logger(
            settings=worker_settings_snapshot(),
            gui_callback=self.log_line.emit,
            job_name="Konvertierung",
        )
        self.log_file_path = str(self._logger.log_file) if self._logger.log_file else None
        self._run_start_ts: float | None = None
        self._initialize_gpu_log_context()

    def _initialize_gpu_log_context(self) -> None:
        try:
            from ..core.gpu_detection import best_encoder, detect_gpus

            self._log_gpu_list = [gpu.name for gpu in detect_gpus()]
            encoder = self.encoder_options.get("encoder", "cpu")
            self._log_enc_name = best_encoder() if encoder == "auto" else encoder
        except Exception:
            self._log_gpu_list = []
            self._log_enc_name = self.encoder_options.get("encoder", "cpu")

    @coordinated_change
    def set_overwrite_default(self, enabled: bool) -> None:
        self.overwrite_original = bool(enabled)

    def _start_child_worker(self, files: list[str]) -> ConverterThread:
        override = file_override_for_path(self.file_overrides, files[0]) or {}
        overwrite = override.get("overwrite_original")
        if not isinstance(overwrite, bool):
            overwrite = self.overwrite_original
        self._used_overwrite |= overwrite
        for path in files:
            dispatch_log(self._logger, f"Datei-Einstellungen – {path} | Original überschreiben: "
                         f"{'Ja' if overwrite else 'Nein'}", "info")
            self.file_dispatched.emit(path)
        launcher = ParallelWorkerLauncher(
            worker_factory=ConverterThread,
            logger=self._logger,
            registry=self._registry,
            queue_state=self._queue_state,
        )
        return launcher.start(
            files,
            config=replace(self.config, overwrite_original=overwrite),
            encoder_options=self.encoder_options,
            file_overrides=self.file_overrides,
            subtitle_rules=self.subtitle_rules,
            parent=self,
            paused=self._paused,
            abort_requested=self.abort_requested,
            abort_type=self.abort_type,
            log_emit=self.log_line.emit,
            event_emit=self.worker_event.emit,
            relay_crop_decision=self._relay_dv_crop_decision,
            on_file_progress=self._on_child_file_progress,
            on_owned_file_progress=lambda child, path, pct, eta: self._on_child_file_progress(
                path, pct, eta, child=child
            ),
            on_file_result=self._on_child_file_result,
            on_encode_stage_complete=self._on_child_encode_stage_complete,
            dv_postprocess_gate=self._dv_postprocess_gate,
            emit_progress=self._emit_aggregate_progress,
            on_finished=self._on_child_finished,
        )

    @coordinated_change
    def _on_child_file_progress(self, path: str, pct: int, eta_s, *, child=None) -> None:
        path = canonical_owned_input(self._queue_state, child, path)
        if path is None:
            return
        self._file_progress_pct[path] = int(pct)
        self.file_progress.emit(path, pct, eta_s)
        self._emit_aggregate_progress()

    @coordinated_change
    def _on_child_encode_stage_complete(
        self,
        child: ConverterThread,
        input_path: str,
        output_path: str,
    ) -> None:
        self._child_results.on_encode_stage_complete(
            child,
            input_path,
            output_path,
            abort_requested=self.abort_requested,
            start_pending_workers=self._start_pending_workers,
            emit_encode_stage_complete=self.encode_stage_complete.emit,
            emit_aggregate_progress=self._emit_aggregate_progress,
            finish_if_done=self._finish_if_done,
        )

    @coordinated_change
    def _on_child_file_result(
        self,
        child: ConverterThread,
        input_path: str,
        output_path: str,
        status: str,
    ) -> None:
        self._child_results.on_file_result(
            child,
            input_path,
            output_path,
            status,
            abort_requested=self.abort_requested,
            start_pending_workers=self._start_pending_workers,
            emit_file_result=self.file_result.emit,
            emit_aggregate_progress=self._emit_aggregate_progress,
            finish_if_done=self._finish_if_done,
        )

    @coordinated_change
    def _on_child_finished(self, child: ConverterThread) -> None:
        self._hold_child_crop_reviews(child)
        self._child_results.on_finished(
            child,
            abort_requested=self.abort_requested,
            start_pending_workers=self._start_pending_workers,
            emit_file_result=self.file_result.emit,
            emit_file_progress=self.file_progress.emit,
            logger_error=self._logger_error,
            emit_aggregate_progress=self._emit_aggregate_progress,
            finish_if_done=self._finish_if_done,
        )

    def _sync_child_maps(self, child: ConverterThread, input_path: str | None = None) -> None:
        self._registry.sync_child_maps(child, input_path)

    def _mark_child_unreported_files_failed(self, child: ConverterThread) -> None:
        self._child_results.mark_unreported_files_failed(
            child,
            emit_file_result=self.file_result.emit,
            emit_file_progress=self.file_progress.emit,
            logger_error=self._logger_error,
        )

    def _worker_load(self, worker: ConverterThread) -> int:
        try:
            current = 1 if getattr(worker._queue, "current_file", None) else 0
            return current + len(getattr(worker, "files", []) or [])
        except Exception:
            return 9999
