"""Share running source probes and keep a bounded cache of successful results."""
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from shutil import which
from threading import Condition

from .media_analyzer_io import AnalysisStoppedError
from .mediainfo_probe_settings import read_mediainfo_probe_settings

_MAX_ENTRIES = 32
_MAX_BATCH_ENTRIES = 1024
_results = OrderedDict()
_batch_paths = set()
_batch_results = {}
_condition = Condition()
_in_flight = {}


def retain_source_batch(paths):
    """Keep probes for the last preview batch until its files are processed."""
    selected = set()
    for path in paths:
        selected.add(str(path))
        if len(selected) == _MAX_BATCH_ENTRIES:
            break
    with _condition:
        _batch_paths.clear()
        _batch_paths.update(selected)
        for path in tuple(_batch_results):
            if path not in selected:
                del _batch_results[path]


class _SourceProbe:
    def __init__(self):
        self.has_listener = False
        self.preliminary = None
        self.done = False
        self.result = None

    def wants_preliminary(self):
        with _condition:
            return self.has_listener

    def publish(self, result):
        snapshot = deepcopy(result)
        with _condition:
            self.preliminary = snapshot
            _condition.notify_all()

    def wait(self, on_probe, is_cancelled):
        while True:
            require_analysis_running(is_cancelled)
            with _condition:
                preliminary = self.preliminary if on_probe is not None else None
                if self.done and preliminary is None:
                    return self.result
                if preliminary is None:
                    _condition.wait(timeout=0.1 if is_cancelled is not None else None)
                    continue
            on_probe(deepcopy(preliminary))
            on_probe = None


def _file_signature(path):
    info = Path(path).stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _tool_signature(command):
    path = str(command or "")
    if not path:
        return "", None
    executable = path if Path(path).is_absolute() else which(path) or path
    try:
        return executable, _file_signature(executable)
    except OSError:
        return executable, None


def source_analysis_key(path, tools, *, plan=None):
    if plan is None:
        plan = read_mediainfo_probe_settings()
    return (
        str(path), _file_signature(path), plan,
        tuple(_tool_signature(getattr(tools, name, None))
              for name in ("ffprobe", "mediainfo", "mkvmerge")),
    )


def source_sample_key(path, tool):
    executable, signature = _tool_signature(tool)
    if signature is None:
        return None
    source = str(Path(path).absolute())
    return source, _file_signature(source), executable, signature


def reusable_source_info(info):
    return (getattr(info, "primary_video", None) is not None
            and getattr(info, "ffmpeg_stream_indices_trusted", False)
            and not getattr(info, "analysis_warnings", ()))


def require_analysis_running(is_cancelled):
    if is_cancelled is not None and is_cancelled():
        raise AnalysisStoppedError("Quellmedienanalyse abgebrochen.")


def _run_source_probe(key, flight, analyze, is_current, on_probe, is_cancelled):
    def publish(result):
        flight.publish(result)
        if on_probe is not None:
            on_probe(deepcopy(result))

    snapshot = None
    cacheable = False
    try:
        result = analyze(publish, flight.wants_preliminary)
        require_analysis_running(is_cancelled)
        if not is_current():
            return None
        snapshot = deepcopy(result)
        cacheable = reusable_source_info(result.media_info)
        return result
    finally:
        with _condition:
            flight.result = snapshot
            flight.done = True
            if cacheable:
                _cache_result(key, snapshot)
            del _in_flight[key]
            _condition.notify_all()


def _cache_result(key, snapshot):
    path = key[0]
    if path in _batch_paths:
        _batch_results[path] = (key, snapshot)
    _results[key] = snapshot
    _results.move_to_end(key)
    if len(_results) > _MAX_ENTRIES:
        _results.popitem(last=False)


def share_source_analysis(key, analyze, *, is_current, on_probe, is_cancelled):
    while True:
        require_analysis_running(is_cancelled)
        with _condition:
            batch_key, batch_result = _batch_results.get(key[0], (None, None))
            if batch_key == key:
                cached = batch_result
                break
            cached = _results.get(key)
            if cached is not None:
                _cache_result(key, cached)
                break
            flight = _in_flight.get(key)
            owns_probe = flight is None
            if owns_probe:
                flight = _in_flight[key] = _SourceProbe()
            flight.has_listener |= on_probe is not None
        if owns_probe:
            return _run_source_probe(key, flight, analyze, is_current, on_probe, is_cancelled)
        result = flight.wait(on_probe, is_cancelled)
        if not is_current():
            return None
        if result is not None:
            return deepcopy(result)
    return deepcopy(cached)
