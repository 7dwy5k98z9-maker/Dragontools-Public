"""Measure move phases without affecting a live transaction."""
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

from .callback_dispatch import best_effort_callback


@contextmanager
def measure_move_phase(log, source, phase):
    started = perf_counter()
    try:
        yield
    finally:
        elapsed = perf_counter() - started
        best_effort_callback(log, f"{Path(source).name} · {phase} {elapsed:.2f} s", "info")
