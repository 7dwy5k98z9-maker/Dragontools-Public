"""Estimate missing copied audio bitrates from a short packet sample."""
from __future__ import annotations

import json
from collections import OrderedDict, defaultdict
from subprocess import TimeoutExpired
from threading import Event, Lock

from .media_duration import positive_seconds
from .process_runner import run_analysis_tool
from .source_analysis_cache import source_sample_key
from .type_utils import _safe_int

_MAX_SAMPLES = 32
_samples = OrderedDict()
_sampling = {}
_lock = Lock()


def _sample_key(path, ffprobe, intervals):
    try:
        signature = source_sample_key(path, ffprobe)
    except OSError:
        return None
    return (signature, intervals) if signature is not None else None


def estimate_audio_bitrates(
    ffprobe, path, duration, indices, *, run_process=run_analysis_tool, is_cancelled=None,
) -> dict[int, int]:
    if not ffprobe or not path or not indices:
        return {}
    indices = frozenset(indices)
    starts = (0, duration / 2, duration - 2) if duration >= 12 else (0,)
    intervals = ",".join(f"{start:.3f}%+2" for start in starts)
    key = _sample_key(path, ffprobe, intervals)
    stopped = is_cancelled or (lambda: False)
    if stopped():
        return {}
    if key is None:
        rates = _sample_packets(ffprobe, path, intervals, run_process)
        if stopped():
            return {}
        return {index: rates[index] for index in indices if index in rates}

    while not stopped():
        with _lock:
            cached = _samples.get(key)
            if cached is not None and cached.keys() >= indices:
                _samples.move_to_end(key)
                return {index: cached[index] for index in indices}
            pending = _sampling.get(key)
            if pending is None:
                pending = _sampling[key] = Event()
                break
        if pending.wait(timeout=0.1) and _sample_key(path, ffprobe, intervals) != key:
            return {}
    else:
        return {}

    try:
        rates = _sample_packets(ffprobe, path, intervals, run_process)
        if stopped() or _sample_key(path, ffprobe, intervals) != key:
            return {}
        if rates:
            with _lock:
                _samples[key] = rates
                _samples.move_to_end(key)
                if len(_samples) > _MAX_SAMPLES:
                    _samples.popitem(last=False)
        return {index: rates[index] for index in indices if index in rates}
    finally:
        with _lock:
            del _sampling[key]
            pending.set()


def _sample_packets(ffprobe, path, intervals, run_process) -> dict[int, int]:
    command = [str(ffprobe), "-v", "error", "-select_streams", "a", "-read_intervals", intervals,
               "-show_packets", "-show_entries", "packet=stream_index,size,duration_time", "-of", "json", "-i", str(path)]
    try:
        result = run_process(command, timeout=5, allow_error=True)
        if result.returncode:
            return {}
        packets = json.loads(result.stdout).get("packets", [])
    except (OSError, RuntimeError, TimeoutExpired, ValueError, AttributeError):
        return {}
    if not isinstance(packets, list):
        return {}

    totals = defaultdict(lambda: [0, 0.0])
    for packet in packets:
        if not isinstance(packet, dict):
            continue
        index = _safe_int(packet.get("stream_index"), -1)
        seconds = positive_seconds(packet.get("duration_time"))
        size = _safe_int(packet.get("size"), 0)
        if index >= 0 and seconds is not None and size > 0:
            totals[index][0] += size
            totals[index][1] += seconds
    return {index: round(size * 8 / seconds) for index, (size, seconds) in totals.items()}
