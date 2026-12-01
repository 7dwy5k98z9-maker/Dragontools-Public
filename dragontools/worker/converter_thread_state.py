# -*- coding: utf-8 -*-
"""Gebündelter Runtime-/Session-State für :class:`ConverterThread`.

Die Modelle sind absichtlich Qt-unabhängig. Sie reduzieren die zuvor flache
Menge lose gehaltener Attribute am QThread und machen Ownership explizit:

- ``ConverterJobState``: unveränderliche Laufparameter plus bewusst mutable
  Per-Datei-/Regel-Mappings.
- ``ConverterControlState``: Pause, Abort und aktueller Child-Prozess.
- ``ConverterSessionState``: Ergebnis-/Anzeige-/Diagnosezustand eines Laufs.
- ``ConverterServiceRegistry``: Composition-Root-Container für Services; keine
  Fachlogik und keine implizite Service-Erzeugung.

"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from subprocess import Popen
import threading
from typing import Any
from copy import deepcopy

from .converter_config import ConverterConfig
from ..core.conversion_artifacts import ArtifactRegistry


@dataclass(slots=True)
class ConverterJobState:
    codec: str
    crf: int
    preset: str
    scale_mode: str
    overwrite_original: bool
    strip_only: bool
    encoder_options: dict
    file_overrides: dict
    subtitle_rules: dict
    tv_path: str | None
    anime_path: str | None
    filme_path: str | None

    @classmethod
    def from_config(cls, config: ConverterConfig) -> "ConverterJobState":
        return cls(
            codec=config.codec,
            crf=config.crf,
            preset=config.preset,
            scale_mode=config.scale_mode,
            overwrite_original=bool(config.overwrite_original),
            strip_only=bool(config.strip_only),
            encoder_options=deepcopy(config.encoder_options or {}),
            file_overrides=deepcopy(config.file_overrides or {}),
            subtitle_rules=deepcopy(config.subtitle_rules or {}),
            tv_path=config.tv_path,
            anime_path=config.anime_path,
            filme_path=config.filme_path,
        )


@dataclass(slots=True)
class ConverterControlState:
    abort_requested: bool = False
    abort_type: str | None = None
    paused: bool = False
    pause_event: threading.Event = field(default_factory=threading.Event)
    current_process: Popen | None = None
    process_lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        # Historischer Worker-Vertrag: ein neuer Worker startet nicht pausiert.
        self.pause_event.set()


@dataclass(slots=True)
class ConverterSessionState:
    all_input_files: list[str]
    artifacts: ArtifactRegistry = field(default_factory=ArtifactRegistry)
    keep_verbose_log: bool = False
    suppress_session_header: bool = False
    display_index_by_path: Mapping[str, int] = field(default_factory=dict)
    display_total: int | None = None
    dv_crop_decisions: dict[str, dict] = field(default_factory=dict)
    dv_crop_decision_lock: threading.Lock = field(default_factory=threading.Lock)
    run_start_ts: float | None = None

    @property
    def sidecar_outputs(self) -> dict[str, list[str]]:
        return self.artifacts.sidecar_outputs

    @property
    def postprocess_outputs(self) -> dict[str, list[dict]]:
        return self.artifacts.postprocess_outputs

    @property
    def failure_details(self) -> dict[str, dict]:
        return self.artifacts.failure_details


@dataclass(slots=True)
class ConverterServiceRegistry:
    """Reiner Service-Container; Service-Erzeugung bleibt in Composition Roots."""

    tools: Any = None

    progress: Any = None
    detection: Any = None
    stream_args: Any = None
    strip: Any = None

    archive: Any = None
    pipeline_decision: Any = None
    output_paths: Any = None
    replace: Any = None
    cleanup: Any = None
    encode_plan: Any = None
    result: Any = None

    hdrplus: Any = None
    media_analysis: Any = None
    standard_pipeline: Any = None
    output_verifier: Any = None
    duration_repair: Any = None
    dv_pipeline: Any = None
    av1_dv_pipeline: Any = None
    av1_hdrplus_pipeline: Any = None
    postprocess: Any = None
    postprocess_coordinator: Any = None
    source_visual_check: Any = None
    quality_target: Any = None
    workflow_services: Any = None
    workflow_runner: Any = None
