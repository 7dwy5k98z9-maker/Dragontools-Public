"""Bounded, evenly distributed crop probes and their persistent policy."""
from dataclasses import dataclass
from math import isfinite

from . import settings_conversion as cfg
from .settings_access import settings_int, settings_text


STATISTICAL_AUTOCROP_FIELDS = (
    (cfg.SET_KEY_AUTOCROP_STAT_POINTS, "autocrop_stat_points", 5, 2, 50),
    (cfg.SET_KEY_AUTOCROP_STAT_OFFSETS, "autocrop_stat_offsets", "auto", "auto", ("auto", "film", "series", "manual")),
    (cfg.SET_KEY_AUTOCROP_STAT_SKIP_START, "autocrop_stat_skip_start_s", 300, 0, 14400),
    (cfg.SET_KEY_AUTOCROP_STAT_SKIP_END, "autocrop_stat_skip_end_s", 900, 0, 14400),
    (cfg.SET_KEY_AUTOCROP_STAT_REGION, "autocrop_stat_region", "full", "full", ("full", "central")),
    (cfg.SET_KEY_AUTOCROP_STAT_CENTRAL_PERCENT, "autocrop_stat_central_percent", 50, 1, 100),
)


def statistical_autocrop_options(settings):
    options = {}
    for key, name, default, low, high in STATISTICAL_AUTOCROP_FIELDS:
        if isinstance(default, int):
            options[name] = settings_int(settings, key, default, minimum=low, maximum=high)
        else:
            options[name] = settings_text(settings, key, default, allowed=high)
    return options


class _OptionSettings:
    def __init__(self, options):
        self.options = options or {}

    def value(self, key, default=None, **_kwargs):
        return self.options.get(key.removeprefix("convert/"), default)


def duration_crop_margins(duration_s):
    """Intro/outro exclusions, using the video's duration rather than its name."""
    for minutes, start, end in ((20, 30, 60), (40, 60, 180), (70, 120, 300), (115, 300, 600)):
        if duration_s < minutes * 60:
            return start, end
    return 480, 900


@dataclass(frozen=True, slots=True)
class AutoCropSamplePlan:
    offsets: tuple[float, ...]
    probe_duration_s: float
    region_start_s: float
    region_end_s: float


def statistical_autocrop_plan(duration_s, probe_duration_s=45, options=None):
    """Place N probe windows inside the selected, optionally central interval.

    The first window starts at the interval's beginning and the last finishes
    at its end. No probe includes excluded intro/outro frames. Very short
    intervals use one shortened window, without duplicate probes.
    """
    try:
        duration_s = float(duration_s)
        probe_duration_s = float(probe_duration_s)
    except (TypeError, ValueError):
        return None
    if not isfinite(duration_s) or duration_s <= 0 or not isfinite(probe_duration_s) or probe_duration_s <= 0:
        return None
    options = statistical_autocrop_options(_OptionSettings(options))
    mode = options["autocrop_stat_offsets"]
    count = options["autocrop_stat_points"]
    if mode == "auto" and duration_s < 600:
        start, end, count = 0, 0, 1
    elif mode == "auto":
        start, end = duration_crop_margins(duration_s)
    elif mode == "film":
        start, end = 300, 900
    elif mode == "series":
        start, end = 120, 300
    else:
        start, end = options["autocrop_stat_skip_start_s"], options["autocrop_stat_skip_end_s"]
    end = duration_s - end
    if end <= start:
        return None
    if options["autocrop_stat_region"] == "central":
        inset = (end - start) * (1 - options["autocrop_stat_central_percent"] / 100) / 2
        start, end = start + inset, end - inset
    window = min(probe_duration_s, end - start)
    last_start = end - window
    if count == 1 or last_start <= start:
        offsets = ((start + last_start) / 2,)
    else:
        offsets = tuple(start + (last_start - start) * index / (count - 1) for index in range(count))
    return AutoCropSamplePlan(offsets, window, start, end)
