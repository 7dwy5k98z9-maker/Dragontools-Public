# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
from typing import Callable

from ..core.path_syntax import display_name, normalize_user_path, path_compare_key
from .worker_contracts import RemoveFileStatus, normalize_worker_path
from .log_dispatch import dispatch_log


LogFn = Callable[[str, str], None]


class ConverterQueueState:
    """Thread-safe Live-Queue-Zustand für ConverterThread."""

    def __init__(self, files: list[str]):
        self.files = list(files)
        self._file_keys = {normalize_worker_path(path) for path in self.files}
        self.initial_total = len(self.files)
        self.lock = threading.Lock()
        self.current_file: str | None = None
        self.done_files: set[str] = set()
        self.skip_files: set[str] = set()
        self.pending_remove_files: set[str] = set()
        self.closed = False

    def add_file(self, path: str, log: LogFn, *, before_enqueue=None) -> bool:
        path = normalize_user_path(path)
        path_n = path_compare_key(path)
        name = display_name(path)

        with self.lock:
            if self.closed:
                return False
            current_n = normalize_worker_path(self.current_file) if self.current_file else None
            done_n = {normalize_worker_path(p) for p in self.done_files}

            if path_n == current_n or path_n in self._file_keys or path_n in done_n:
                return False

            if before_enqueue is not None:
                before_enqueue(path)
            self.files.append(path)
            self._file_keys.add(path_n)

        dispatch_log(log, f"➕ Queue: {name} hinzugefügt.", "info")
        return True

    def remove_file(self, path: str, log: LogFn, *, preserve_active: bool = False) -> RemoveFileStatus:
        path = normalize_user_path(path)
        path_n = path_compare_key(path)
        name = display_name(path)

        with self.lock:
            if self.current_file and normalize_worker_path(self.current_file) == path_n:
                if preserve_active:
                    return RemoveFileStatus.CURRENT
                if self.current_file in self.pending_remove_files:
                    status = RemoveFileStatus.CURRENT
                    message, level = f"'{name}' ist bereits zur Entfernung nach Abschluss vorgemerkt.", "info"
                else:
                    self.pending_remove_files.add(self.current_file)
                    status = RemoveFileStatus.PENDING_REMOVE
                    message, level = f"'{name}' läuft gerade und wird nach Abschluss aus der Queue entfernt.", "warn"
            else:
                status = RemoveFileStatus.NOT_FOUND
                message, level = f"Queue: '{name}' war nicht mehr vorhanden.", "warn"
                for i, queued_path in enumerate(self.files):
                    if normalize_worker_path(queued_path) == path_n:
                        del self.files[i]
                        self._file_keys.discard(path_n)
                        self.skip_files.discard(queued_path)
                        self.pending_remove_files.discard(queued_path)
                        status = RemoveFileStatus.REMOVED
                        message, level = f"Queue: '{name}' entfernt.", "info"
                        break
                completed = {p for p in self.done_files if normalize_worker_path(p) == path_n}
                if completed:
                    if preserve_active:
                        return RemoveFileStatus.CURRENT
                    self.done_files.difference_update(completed)
                    self.skip_files.difference_update(
                        p for p in list(self.skip_files) if normalize_worker_path(p) == path_n)
                    self.pending_remove_files.difference_update(completed)
                    status = RemoveFileStatus.REMOVED
                    message, level = f"Queue: '{name}' entfernt; erneutes Hinzufügen möglich.", "info"
        dispatch_log(log, message, level)
        return status

    def is_current(self, path: str) -> bool:
        with self.lock:
            return bool(self.current_file) and normalize_worker_path(self.current_file) == normalize_worker_path(path)

    def reorder_waiting_files(self, new_order: list[str]) -> None:
        with self.lock:
            done_n = {normalize_worker_path(p) for p in self.done_files}
            skip_n = {normalize_worker_path(p) for p in self.skip_files}
            curr_n = normalize_worker_path(self.current_file) if self.current_file else None
            # Reordering must never assign work owned by another child. Keep
            # omitted local entries too: a GUI snapshot can race with add_file.
            waiting = {
                normalize_worker_path(p): p for p in self.files
                if normalize_worker_path(p) not in done_n
                and normalize_worker_path(p) not in skip_n
                and normalize_worker_path(p) != curr_n
            }
            reordered = []
            for path in list(new_order or []):
                owned = waiting.pop(normalize_worker_path(path), None)
                if owned is not None:
                    reordered.append(owned)
            reordered.extend(waiting.values())
            self.files = reordered
            self._file_keys = {normalize_worker_path(path) for path in self.files}

    def next_file(self, processed_count: int) -> tuple[str, int] | None:
        with self.lock:
            done_n = {normalize_worker_path(p) for p in self.done_files}
            while self.files and normalize_worker_path(self.files[0]) in done_n:
                removed = self.files.pop(0)
                self._file_keys.discard(normalize_worker_path(removed))

            if not self.files:
                self.closed = True
                return None

            path = self.files[0]
            self.current_file = path
            total_now = processed_count + len(self.files)
            return path, total_now

    def complete_current(self, path: str) -> None:
        with self.lock:
            if path not in self.pending_remove_files:
                self.done_files.add(path)
            self.skip_files.discard(path)
            self.pending_remove_files.discard(path)
            self.current_file = None
            self._file_keys.discard(normalize_worker_path(path))
            if self.files and self.files[0] == path:
                self.files.pop(0)

    def total_after_processed(self, processed_count: int) -> int:
        with self.lock:
            return processed_count + len(self.files)
