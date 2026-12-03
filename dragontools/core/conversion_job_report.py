"""Measurements scoped to one conversion on its worker thread."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from time import perf_counter

_active_report = ContextVar("conversion_job_report", default=None)


class ConversionJobReport:
    def __init__(self):
        self.started = perf_counter()
        self.phases = {}
        self.tools = Counter()
        self.content_reads = 0
        self.content_bytes = 0
        self.packet_scans = 0

    @contextmanager
    def activate(self):
        token = _active_report.set(self)
        try:
            yield
        finally:
            _active_report.reset(token)

    def measure(self, phase, callback, *args):
        started = perf_counter()
        try:
            return callback(*args)
        finally:
            self.phases[phase] = perf_counter() - started

    def snapshot(self):
        return {
            "elapsed_s": round(perf_counter() - self.started, 3),
            "phases_s": {name: round(seconds, 3) for name, seconds in self.phases.items()},
            "tools": dict(self.tools),
            "content_reads": self.content_reads,
            "content_bytes": self.content_bytes,
            "packet_scans": self.packet_scans,
        }

    def format(self, source, *, outcome, repair_method="", repair_attempted=False):
        phases = " | ".join(f"{name} {seconds:.2f} s" for name, seconds in self.phases.items())
        tools = ", ".join(f"{name} ×{count}" for name, count in sorted(self.tools.items())) or "keine"
        detail = f" | Laufzeitreparatur {repair_method or 'versucht'}" if repair_attempted else ""
        return (
            f"Auftragsbericht {Path(source).name} [{outcome}] – Gesamt {perf_counter() - self.started:.2f} s"
            f" | {phases} | Erfasste Werkzeugstarts {tools}"
            f" | Datei-SHA-Lesungen {self.content_reads} ({self.content_bytes} Byte)"
            f" | Paket-SHA-Scans {self.packet_scans}{detail}"
        )


def record_tool_start(command):
    report = _active_report.get()
    if report is not None:
        report.tools[Path(command[0]).stem] += 1


def record_content_read(size):
    report = _active_report.get()
    if report is not None:
        report.content_reads += 1
        report.content_bytes += size


def record_packet_scan():
    report = _active_report.get()
    if report is not None:
        report.packet_scans += 1
