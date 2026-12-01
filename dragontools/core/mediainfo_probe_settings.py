"""Persist the source MediaInfo probe sequence as one setting."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re

from .settings_access import app_qsettings, settings_value

SET_KEY_MEDIAINFO_PROBES = "analysis/mediainfo_probes"
MAX_PROBE_TIMEOUT_S = 2_147_483_647  # QSpinBox integer limit.


@dataclass(frozen=True, slots=True)
class MediaInfoAttempt:
    parse_speed: str | None
    timeout_s: int


@dataclass(frozen=True, slots=True)
class MediaInfoProbeSettings:
    attempts: tuple[MediaInfoAttempt, ...]
    mediainfo_first: bool = False


DEFAULT_MEDIAINFO_PROBES = MediaInfoProbeSettings((
    MediaInfoAttempt(None, 10),
    MediaInfoAttempt("0.1", 10),
    MediaInfoAttempt("0", 10),
))


def parse_mediainfo_speed(text: str) -> str | None:
    speed = text.strip().casefold()
    if speed in {"", "standard"}:
        return None
    speed = speed.removeprefix("--parsespeed=").replace(",", ".")
    if not re.fullmatch(r"(?:0(?:\.[0-9]+)?|1(?:\.0+)?)", speed):
        raise ValueError("ParseSpeed muss zwischen 0 und 1 liegen.")
    return speed.rstrip("0").rstrip(".") if "." in speed else speed


def read_mediainfo_probe_settings(settings=None) -> MediaInfoProbeSettings:
    if settings is None:
        settings = app_qsettings()
    raw = settings_value(settings, SET_KEY_MEDIAINFO_PROBES)
    if not isinstance(raw, str):
        return DEFAULT_MEDIAINFO_PROBES
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return DEFAULT_MEDIAINFO_PROBES
        order = data["mediainfo_first"]
        rows = data["attempts"]
        if type(order) is not bool or not isinstance(rows, list):
            return DEFAULT_MEDIAINFO_PROBES
        attempts = tuple(_decode_attempt(row) for row in rows)
    except (KeyError, TypeError, ValueError):
        return DEFAULT_MEDIAINFO_PROBES
    return MediaInfoProbeSettings(attempts, order)


def _decode_attempt(row) -> MediaInfoAttempt:
    speed, timeout = row["parse_speed"], row["timeout_s"]
    if speed is not None and not isinstance(speed, str):
        raise ValueError("Ungültiger ParseSpeed.")
    if type(timeout) is not int or not 1 <= timeout <= MAX_PROBE_TIMEOUT_S:
        raise ValueError("Ungültiges Zeitlimit.")
    return MediaInfoAttempt(parse_mediainfo_speed(speed or ""), timeout)


def write_mediainfo_probe_settings(settings, probes: MediaInfoProbeSettings) -> None:
    settings.setValue(SET_KEY_MEDIAINFO_PROBES, json.dumps({
        "mediainfo_first": probes.mediainfo_first,
        "attempts": [{"parse_speed": row.parse_speed, "timeout_s": row.timeout_s} for row in probes.attempts],
    }))
