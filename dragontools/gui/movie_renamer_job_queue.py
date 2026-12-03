# -*- coding: utf-8 -*-
"""Thread-safe priority queue for Renamer metadata lookup jobs."""
from __future__ import annotations

from collections import deque
from threading import Condition
from typing import Iterable

from ..core.path_syntax import path_compare_key


class RenamerResolveJobQueue:
    """Allows GUI-side reprioritization/cancellation while the worker keeps running."""

    def __init__(self, jobs: Iterable[tuple] = ()) -> None:
        self._jobs = deque(jobs)
        self._priority_jobs = deque()
        self._condition = Condition()
        self._closed = False
        self._active_key = ""
        self._active_priority = False
        self._active_cancelled = False
        self._active_paused = False

    @staticmethod
    def _job_key(job: tuple) -> str:
        return path_compare_key(job[1]) if len(job) > 1 else ""

    def take(self, *, grace_seconds: float = 0.15) -> tuple | None:
        """Return the next job, briefly waiting for a late GUI priority request."""
        with self._condition:
            if self._closed:
                return None
            ready = self._condition.wait_for(
                lambda: self._closed or self._priority_jobs or self._jobs,
                timeout=max(0.0, float(grace_seconds)),
            )
            if self._closed or not ready:
                self._closed = True
                return None
            self._active_priority = bool(self._priority_jobs)
            job = (self._priority_jobs if self._active_priority else self._jobs).popleft()
            self._active_key = self._job_key(job)
            self._active_cancelled = False
            self._active_paused = False
            return job

    @property
    def active_priority(self) -> bool:
        with self._condition:
            return self._active_priority

    def should_pause(self) -> bool:
        with self._condition:
            if not self._active_priority and self._priority_jobs:
                self._active_paused = True
            return self._closed or self._active_cancelled or self._active_paused

    def wait_for_pause(self, delay: float) -> bool:
        with self._condition:
            return self._condition.wait_for(self.should_pause, timeout=delay)

    def complete(self, job: tuple) -> bool:
        """Publish the active job or put interrupted background work back in the queue."""
        with self._condition:
            if self.should_pause():
                if self._active_paused and not (self._active_cancelled or self._closed):
                    self._jobs.appendleft(job)
                self._active_key = ""
                return False
            self._active_key = ""
            return True

    def prepend(self, jobs: Iterable[tuple]) -> int:
        """Put jobs in front and drop older still-pending jobs for the same paths."""
        incoming = list(jobs)
        if not incoming:
            return 0
        keys = {self._job_key(job) for job in incoming}
        keys.discard("")
        with self._condition:
            if self._closed:
                return 0
            self._drop_pending(keys)
            self._priority_jobs.extendleft(reversed(incoming))
            self._condition.notify_all()
        return len(incoming)

    def cancel_paths(self, paths: Iterable[str]) -> int:
        """Remove jobs that have not started yet for the supplied source paths."""
        keys = {path_compare_key(path) for path in paths if str(path or "").strip()}
        if not keys:
            return 0
        with self._condition:
            removed = self._drop_pending(keys)
            self._condition.notify_all()
            return removed

    def _drop_pending(self, keys: set[str]) -> int:
        if self._active_key in keys:
            self._active_cancelled = True
        before = len(self._jobs) + len(self._priority_jobs)
        self._jobs = deque(job for job in self._jobs if self._job_key(job) not in keys)
        self._priority_jobs = deque(job for job in self._priority_jobs if self._job_key(job) not in keys)
        return before - len(self._jobs) - len(self._priority_jobs)

    def close(self) -> None:
        """Reject further work and release jobs on every terminal worker path."""
        with self._condition:
            self._closed = True
            self._jobs.clear()
            self._priority_jobs.clear()
            self._condition.notify_all()
