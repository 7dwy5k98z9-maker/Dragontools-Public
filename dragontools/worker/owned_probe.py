"""Adapt subprocess-shaped analysis calls to the existing owned tool runner."""
import subprocess
from functools import partial

from ..core.audio_rate_probe import estimate_audio_bitrates
from .tool_runner import run_tool
from .verification_control import require_running, stopped


def owned_audio_rate_probe(worker, ffprobe):
    return partial(
        estimate_audio_bitrates, ffprobe,
        run_process=owned_probe_runner(worker, label="Audiobitrate für Dateigrößenziel"),
        is_cancelled=lambda: stopped(worker=worker),
    )


def owned_probe_runner(worker, *, label='Medienprüfung', retry_on_timeout=False):
    def run(command, *, timeout=60, **_options):
        require_running(worker=worker)
        result = run_tool(command, label=label, timeout_s=timeout, worker=worker)
        if retry_on_timeout and result.timed_out and not result.aborted:
            require_running(worker=worker)
            raise subprocess.TimeoutExpired(command, timeout)
        require_running(result, worker)
        return result
    return run
