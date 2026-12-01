"""Bounded in-memory reuse of completed source analysis."""
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from shutil import which
from threading import Lock

from .mediainfo_probe_settings import read_mediainfo_probe_settings

_MAX_ENTRIES = 32
_results = OrderedDict()
_lock = Lock()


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


def reusable_source_info(info):
    return (getattr(info, "primary_video", None) is not None
            and getattr(info, "ffmpeg_stream_indices_trusted", False)
            and not getattr(info, "analysis_warnings", ()))


def cached_source_analysis(key):
    with _lock:
        result = _results.get(key)
        if result is not None:
            _results.move_to_end(key)
    return deepcopy(result)


def cache_source_analysis(key, result):
    snapshot = deepcopy(result)
    with _lock:
        _results[key] = snapshot
        _results.move_to_end(key)
        if len(_results) > _MAX_ENTRIES:
            _results.popitem(last=False)
