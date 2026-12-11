# -*- coding: utf-8 -*-
"""Qt-independent state models for parallel conversion coordination."""
from __future__ import annotations
import logging
from collections.abc import Mapping
from threading import RLock
from types import MappingProxyType
from .parallel_queue_coordination import coordinated_change, canonical_owned_input

from dataclasses import dataclass, field, replace

from ..core.path_syntax import path_compare_key
from ..core.conversion_artifacts import ArtifactRegistry, ConversionArtifactBundle, bundles_from_worker


@dataclass
class ParallelQueueState:
    files: list[str]
    lock: object = field(default_factory=RLock, init=False, repr=False, compare=False)
    pending_files: list[str] = field(init=False)
    assigned: dict[str, object] = field(default_factory=dict)
    individually_paused: set[str] = field(default_factory=set)
    file_progress_pct: dict[str, int] = field(default_factory=dict)
    terminal_inputs: set[str] = field(default_factory=set)
    postprocessing_inputs: set[str] = field(default_factory=set)
    crop_reviews: dict = field(default_factory=dict)
    dv_postprocessing_inputs: set[str] = field(default_factory=set)
    display_index_by_path: Mapping[str, int] = field(default_factory=dict)
    file_keys: set[str] = field(default_factory=set)
    display_total: int = 0
    duplicate_inputs_ignored: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for raw_path in list(self.files):
            path = str(raw_path or "")
            if not path:
                continue
            key = path_compare_key(path)
            if not key or key in seen:
                if key in seen:
                    self.duplicate_inputs_ignored.append(path)
                continue
            seen.add(key)
            unique.append(path)
        self.files = unique
        self.pending_files = list(self.files)
        self.rebuild_display_positions()

    @coordinated_change
    def rebuild_display_positions(self) -> None:
        self.display_total = len(self.files)
        positions = {
            path_compare_key(path): index
            for index, path in enumerate(self.files, start=1)
        }
        self.file_keys = set(positions)
        self.display_index_by_path = MappingProxyType(positions)

    @coordinated_change
    def aggregate_progress_percent(self) -> int:
        total = max(1, len(self.files))
        active_fraction = sum(
            max(0, min(100, pct)) / 100.0
            for path, pct in self.file_progress_pct.items()
            if path not in self.terminal_inputs
        )
        value = int(((len(self.terminal_inputs) + active_fraction) / total) * 100)
        if len(self.terminal_inputs) < len(self.files):
            value = min(value, 99)
        return max(0, min(100, value))

    @coordinated_change
    def display_position(self, path: str, fallback_idx: int, fallback_total: int) -> tuple[int, int]:
        try:
            idx = int(self.display_index_by_path.get(path_compare_key(path), fallback_idx))
        except Exception:
            idx = fallback_idx
        try:
            total = int(self.display_total or fallback_total)
        except Exception:
            total = fallback_total
        return max(1, idx), max(1, total)

    @coordinated_change
    def reorder(self, order: list[str]) -> None:
        pending_by_key = {path_compare_key(path): path for path in self.pending_files}
        seen_pending: set[str] = set()
        reordered_pending: list[str] = []
        for path in order:
            key = path_compare_key(path)
            if key in pending_by_key and key not in seen_pending:
                reordered_pending.append(pending_by_key[key])
                seen_pending.add(key)
        for path in self.pending_files:
            key = path_compare_key(path)
            if key not in seen_pending:
                reordered_pending.append(path)
                seen_pending.add(key)
        self.pending_files = reordered_pending

        known_by_key = {path_compare_key(path): path for path in self.files}
        seen: set[str] = set()
        reordered_files: list[str] = []
        for path in order:
            key = path_compare_key(path)
            if key in known_by_key and key not in seen:
                reordered_files.append(known_by_key[key])
                seen.add(key)
        for path in self.files:
            key = path_compare_key(path)
            if key not in seen:
                reordered_files.append(path)
                seen.add(key)
        self.files = reordered_files
        self.rebuild_display_positions()


@dataclass
class ParallelResultState:
    artifacts: ArtifactRegistry = field(default_factory=ArtifactRegistry)
    synthetic_failures: int = 0

    @property
    def sidecar_outputs(self) -> dict[str, list[str]]:
        return self.artifacts.sidecar_outputs

    @property
    def postprocess_outputs(self) -> dict[str, list[dict]]:
        return self.artifacts.postprocess_outputs

    @property
    def failure_details(self) -> dict[str, dict]:
        return self.artifacts.failure_details

    def sync_from_child(self, child, input_path: str | None = None) -> None:
        bundles = bundles_from_worker(child, [input_path] if input_path else None)
        for bundle in bundles:
            self.artifacts.publish(bundle)
        return

@dataclass
class ParallelWorkerRegistry:
    queue_state: ParallelQueueState
    result_state: ParallelResultState
    workers: list[object] = field(default_factory=list)
    active_workers: set[object] = field(default_factory=set)
    postprocessing_workers: set[object] = field(default_factory=set)
    finished_workers: set[object] = field(default_factory=set)
    replace_service: object | None = None

    def active_count(self) -> int:
        return sum(1 for worker in self.active_workers if worker.isRunning())

    def sync_replace_service(self) -> None:
        if self.replace_service is None:
            return
        blocked: set[str] = set()
        archived = 0
        for worker in self.workers:
            service = getattr(worker, "_replace_service", None)
            if service is None:
                continue
            blocked.update(getattr(service, "blocked_move_inputs", set()) or set())
            archived += int(getattr(service, "archiviert", 0) or 0)
        self.replace_service.blocked_move_inputs = blocked
        self.replace_service.archiviert = archived

    def sync_child_maps(self, child, input_path: str | None = None) -> None:
        for bundle in bundles_from_worker(child):
            canonical = canonical_owned_input(self.queue_state, child, bundle.input_path, allow_terminal=True)
            if canonical is None:
                continue
            if input_path is not None and path_compare_key(input_path) != path_compare_key(canonical):
                continue
            self.result_state.artifacts.publish(replace(bundle, input_path=canonical))
        self.sync_replace_service()

    def unreported_child_files(self, child) -> list[str]:
        terminal_keys = {
            path_compare_key(path)
            for path in (self.queue_state.terminal_inputs | self.queue_state.postprocessing_inputs)
        }
        candidates: list[str] = []
        for attr in ("_all_input_files", "files"):
            values = getattr(child, attr, None)
            if isinstance(values, (list, tuple, set)):
                candidates.extend(str(path) for path in values if str(path or ""))
        queue = getattr(child, "_queue", None)
        current = getattr(queue, "current_file", None)
        if current:
            candidates.append(str(current))
        queue_files = getattr(queue, "files", None)
        if isinstance(queue_files, (list, tuple, set)):
            candidates.extend(str(path) for path in queue_files if str(path or ""))
        candidates.extend(
            path
            for path in self.queue_state.files
            if self.queue_state.assigned.get(path_compare_key(path)) is child
        )

        result: list[str] = []
        seen: set[str] = set()
        for path in candidates:
            key = path_compare_key(path)
            if (not key or key not in self.queue_state.file_keys or key in seen or key in terminal_keys
                    or self.queue_state.assigned.get(key) is not child):
                continue
            seen.add(key)
            result.append(path)
        return result

    def diagnostic_workers(self) -> list[dict]:
        result: list[dict] = []
        for worker in list(self.active_workers | self.postprocessing_workers):
            if hasattr(worker, "diagnostic_snapshot"):
                try:
                    result.append(worker.diagnostic_snapshot())
                    continue
                except Exception:
                    logging.getLogger(__name__).debug("Unterdrückte Best-Effort-Ausnahme in diagnostic_workers.", exc_info=True)
            result.append(
                {
                    "type": "converter",
                    "running": bool(worker.isRunning()) if hasattr(worker, "isRunning") else False,
                    "paused": bool(getattr(worker, "_paused", False)),
                    "abort_requested": bool(getattr(worker, "abort_requested", False)),
                    "abort_type": getattr(worker, "abort_type", "") or "",
                    "current_file": (getattr(worker, "files", []) or [""])[0],
                    "waiting_files": [],
                    "done_files": [],
                    "pending_remove_files": [],
                    "process_pid": None,
                    "process_command": "",
                }
            )
        return result
