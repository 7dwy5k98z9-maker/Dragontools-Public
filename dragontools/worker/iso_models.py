# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field

# Separate synthetic fallback selection from every nonnegative MakeMKV title ID.
FFMPEG_FALLBACK_TITLE_ID = -1


def dvd_fallback_title_id(number: int) -> int:
    return -1 - number


def dvd_fallback_title_number(title_id: int) -> int | None:
    return -1 - title_id if -100 <= title_id < FFMPEG_FALLBACK_TITLE_ID else None


def iso_title_label(title_id: int) -> str:
    number = dvd_fallback_title_number(title_id)
    if number is not None:
        return f"DVD-Titel {number} (FFmpeg)"
    if title_id == FFMPEG_FALLBACK_TITLE_ID:
        return "FFmpeg-Fallback"
    return f"Titel {title_id}"


class ISOUserAbortError(RuntimeError):
    """Raised internally when an ISO tool run was cancelled by the user."""


@dataclass(slots=True)
class ISOScanResult:
    titles: list[dict] = field(default_factory=list)
    error: str | None = None


@dataclass(slots=True)
class ISOExtractionResult:
    ok: bool
    extracted_files: list[str] = field(default_factory=list)
    error: str | None = None
