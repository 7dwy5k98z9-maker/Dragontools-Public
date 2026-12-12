from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from .verification_control import stopped
from .mp4_default_flags import mp4_chapter_track_ids
from ..core.matroska_writer import matroska_writing_application


def is_attached_picture(stream: dict) -> bool:
    return stream.get("codec_type") == "video" and bool((stream.get("disposition") or {}).get("attached_pic"))


@dataclass(frozen=True, slots=True)
class OutputProbeData:
    format_name: str
    duration_s: float | None
    streams: tuple[dict, ...]
    chapters: tuple[dict, ...] = ()
    writing_application: str = ""
    chapter_track_ids: frozenset[int] = frozenset()

    @property
    def video_streams(self) -> list[dict]:
        # MP4/MOV cover art is reported as codec_type=video with
        # disposition.attached_pic=1.  It is not playable program video and
        # must never satisfy the final "at least one video stream" gate.
        return [
            stream
            for stream in self.streams
            if stream.get("codec_type") == "video"
            and not is_attached_picture(stream)
        ]

    @property
    def attached_picture_streams(self) -> list[dict]:
        return [stream for stream in self.streams if is_attached_picture(stream)]

    @property
    def audio_streams(self) -> list[dict]:
        return [stream for stream in self.streams if stream.get("codec_type") == "audio"]

    @property
    def subtitle_streams(self) -> list[dict]:
        return [stream for stream in self.streams if stream.get("codec_type") == "subtitle"]

    @property
    def data_streams(self) -> list[dict]:
        return [stream for stream in self.streams
                if stream.get("codec_type") == "data" and not self._is_chapter_track(stream)]

    @property
    def chapter_data_streams(self) -> list[dict]:
        return [stream for stream in self.streams
                if stream.get("codec_type") == "data" and self._is_chapter_track(stream)]

    def _is_chapter_track(self, stream):
        if not self.chapter_track_ids or stream.get("codec_tag_string") != "text":
            return False
        try:
            return int(str(stream.get("id")), 0) in self.chapter_track_ids
        except ValueError:
            return False

    @property
    def usable(self) -> bool:
        return bool(self.format_name or self.streams)


def probe_output(
    path: Path,
    *,
    ffprobe_path: str,
    run_process: Callable[..., Any],
    no_window_kwargs: dict[str, Any],
) -> OutputProbeData:
    completed = run_process(
        [
            ffprobe_path,
            "-v", "error",
            "-show_entries",
            (
                "format=format_name,duration:"
                "stream=index,id,codec_type,codec_name,codec_tag_string,profile,width,height,"
                "pix_fmt,bits_per_raw_sample,color_space,color_transfer,color_primaries,color_range,"
                "channels,channel_layout,duration,duration_ts,time_base,start_time:"
                "stream_tags=language,title,handler_name,DURATION,_STATISTICS_WRITING_APP,_STATISTICS_TAGS:"
                "stream_disposition=default,forced,attached_pic:stream_side_data:"
                "chapter=id,start_time,end_time"
            ),
            "-of", "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=10,
        **no_window_kwargs,
    )
    if completed.returncode != 0 or stopped(completed):
        raise RuntimeError((completed.stderr or "ffprobe konnte die Ausgabe nicht lesen.").strip())

    payload = json.loads(completed.stdout or "{}")
    fmt = payload.get("format") or {}
    try:
        duration = float(fmt.get("duration"))
    except (TypeError, ValueError):
        duration = None
    format_name = str(fmt.get("format_name") or "")
    streams = tuple(payload.get("streams") or ())
    chapters = tuple(payload.get("chapters") or ())
    chapter_track_ids = frozenset()
    if "mp4" in format_name.split(",") and chapters and any(
        stream.get("codec_type") == "data" and stream.get("codec_tag_string") == "text"
        for stream in streams
    ):
        chapter_track_ids = frozenset(mp4_chapter_track_ids(path))
    return OutputProbeData(
        format_name=format_name,
        duration_s=duration,
        streams=streams,
        chapters=chapters,
        chapter_track_ids=chapter_track_ids,
        writing_application=(matroska_writing_application(path)
            if "matroska" in str(fmt.get("format_name") or "") else ""),
    )
