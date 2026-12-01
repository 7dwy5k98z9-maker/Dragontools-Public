from __future__ import annotations

from contextlib import contextmanager
from time import monotonic

from ..core.timeout_settings import get_timeout
from .tool_runner import run_tool


class QualityBudgetExceeded(RuntimeError):
    """The overall automatic quality search ran out of time."""


class QualityProcessRunner:
    def __init__(self, *, worker, log, prefix: str, abort_on_request: bool = True) -> None:
        self._worker = worker
        self._log = log
        self._prefix = prefix
        self._abort_on_request = bool(abort_on_request)
        self._deadline: float | None = None

    @property
    def worker(self):
        return self._worker

    @contextmanager
    def time_budget(self, seconds: int):
        previous = self._deadline
        deadline = monotonic() + seconds
        self._deadline = deadline if previous is None else min(previous, deadline)
        try:
            yield
        finally:
            self._deadline = previous

    def run(self, cmd: list[str], *, label: str) -> tuple[int, str, str]:
        if self._deadline is not None and monotonic() >= self._deadline:
            raise QualityBudgetExceeded()
        result = run_tool(
            cmd,
            label=f"{self._prefix}: {label}",
            timeout_s=get_timeout("quality_test_process"),
            worker=self._worker,
            log=lambda message, _level="info": self._log(message),
            abort_on_request=self._abort_on_request,
            absolute_deadline=self._deadline,
        )
        if result.aborted or bool(getattr(self._worker, "_abort", False)):
            raise RuntimeError("Abgebrochen")
        if self._deadline is not None and monotonic() >= self._deadline:
            raise QualityBudgetExceeded()
        if result.timed_out:
            timeout = result.timeout_s
            if timeout is None:
                raise RuntimeError(f"{label} wurde wegen eines Timeouts beendet.")
            raise RuntimeError(f"{label} Timeout nach {float(timeout):.0f}s.")
        if not result.ok:
            raise RuntimeError(f"{label} fehlgeschlagen: {result.combined_output[:2000]}")
        return result.returncode, result.stdout, result.stderr
