import json
import subprocess
from types import SimpleNamespace

import pytest

from dragontools.core import media_analyzer_io, media_analyzer_mkv
from dragontools.core.media_analyzer import analyze_media_with_details
from dragontools.core.media_analyzer_io import AnalysisStoppedError
from dragontools.core.mediainfo_details import build_mediainfo_display_details
from dragontools.core.mediainfo_probe_settings import MediaInfoAttempt, MediaInfoProbeSettings
from dragontools.worker import owned_probe
from dragontools.worker.utility_media_analysis import owned_media_runner


TOOLS = SimpleNamespace(ffprobe="ffprobe", mediainfo="MediaInfo", mkvmerge="mkvmerge")
SOURCE = "Film.mkv"


def _result(payload, returncode=0):
    return SimpleNamespace(stdout=json.dumps(payload), stderr="", returncode=returncode)


def test_ffprobe_publishes_streams_and_dolby_vision_before_mediainfo_retries(monkeypatch):
    monkeypatch.setattr(media_analyzer_io, "tool_available", lambda _: True)
    calls = []
    preliminary = []

    def run(command, *, timeout):
        assert timeout == 10
        calls.append(command[0])
        if "-show_frames" in command:
            return _result({"frames": []})
        if command[0] == TOOLS.ffprobe:
            return _result({
                "format": {"duration": "42", "size": "123", "bit_rate": "2000"},
                "chapters": [{"id": 0}],
                "streams": [
                    {"index": 0, "codec_type": "video", "codec_name": "hevc",
                     "pix_fmt": "yuv420p10le", "color_transfer": "smpte2084",
                     "side_data_list": [{"side_data_type": "DOVI configuration record",
                                         "dv_profile": 7, "dv_level": 6}]},
                    {"index": 2, "codec_type": "audio", "codec_name": "dts",
                     "sample_rate": "48000", "channels": 2, "profile": "DTS-HD MA"},
                    {"index": 3, "codec_type": "subtitle", "codec_name": "subrip",
                     "disposition": {"forced": 1}},
                ],
            })
        assert len(preliminary) == 1
        flags = command[2:-1]
        assert flags == {
            2: [], 3: ["--ParseSpeed=0.1"], 4: ["--ParseSpeed=0"]
        }[len(calls)]
        if not flags:
            raise subprocess.TimeoutExpired(command, timeout)
        if flags == ["--ParseSpeed=0.1"]:
            return _result({"media": {"track": [{"@type": "General"}]}})
        raise RuntimeError("MediaInfo failed")

    analysis = analyze_media_with_details(SOURCE, TOOLS, run_process=run, on_probe=preliminary.append)
    assert calls == ["ffprobe", "MediaInfo", "MediaInfo", "MediaInfo", "ffprobe"]
    for snapshot in (preliminary[0], analysis):
        mi = snapshot.media_info
        assert mi.ffmpeg_stream_indices_trusted
        assert (mi.dv_profile_major, mi.dv_level) == (7, "6")
        details = build_mediainfo_display_details(SOURCE, analysis=snapshot)
        video = dict(details.video_rows)
        assert video["HDR-Format"] == "Dolby Vision"
        assert video["Dolby-Vision-Profil"] == "Profil 7 / Level 6"
        assert dict(details.overview_rows)["Kapitel"] == "1"
        assert details.audio_rows[0]["Spur"] == "#2"
        assert details.audio_rows[0]["Sampling"] == "48.0 kHz"
        assert details.subtitle_rows[0]["Spur"] == "#3"
        assert details.subtitle_rows[0]["Flags"] == "Forced"
        assert json.loads(details.raw_text) == snapshot.ffprobe_json


def test_mediainfo_retry_stops_at_first_success(monkeypatch):
    monkeypatch.setattr(media_analyzer_io, "tool_available", lambda _: True)
    calls = []
    payload = {"media": {"track": [{"@type": "Video", "Format": "HEVC"}]}}

    def run(command, *, timeout):
        calls.append(command)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(command, timeout)
        return _result(payload)

    actual, warnings, found = media_analyzer_io._run_mediainfo_json(SOURCE, TOOLS, run_process=run)
    assert actual == payload and found
    assert len(calls) == 2 and "--ParseSpeed=0.1" in calls[1]
    assert len(warnings) == 1


def test_custom_mediainfo_first_attempts_then_ffprobe_and_matroska(monkeypatch):
    from dragontools.core import media_analyzer

    plan = MediaInfoProbeSettings((MediaInfoAttempt("0.25", 4), MediaInfoAttempt(None, 7)), True)
    monkeypatch.setattr(media_analyzer, "read_mediainfo_probe_settings", lambda: plan)
    monkeypatch.setattr(media_analyzer_io, "tool_available", lambda _: True)
    monkeypatch.setattr(media_analyzer_mkv, "tool_available", lambda _: True)
    calls = []

    def run(command, *, timeout, allow_error=False):
        calls.append((command[0], command[2:-1], timeout))
        if command[0] == TOOLS.mediainfo:
            raise subprocess.TimeoutExpired(command, timeout)
        if command[0] == TOOLS.ffprobe:
            return _result({"streams": []})
        return _result({"tracks": [{"id": 0, "type": "video", "codec": "HEVC"}]})

    result = analyze_media_with_details(SOURCE, TOOLS, run_process=run)
    assert calls[:2] == [("MediaInfo", ["--ParseSpeed=0.25"], 4), ("MediaInfo", [], 7)]
    assert [name for name, _, _ in calls[2:]] == ["ffprobe", "mkvmerge"]
    assert result.media_info.analysis_source == "MKVToolNix"
    assert not result.media_info.ffmpeg_stream_indices_trusted


def test_zero_attempts_skips_source_mediainfo_but_keeps_output_verification(monkeypatch):
    called = []

    def run(command, *, timeout):
        called.append((command, timeout))
        return _result({"media": {"track": [{"@type": "Video", "Format": "HEVC"}]}})

    monkeypatch.setattr(media_analyzer_io, "tool_available", lambda _: True)
    assert media_analyzer_io._run_mediainfo_json(SOURCE, TOOLS, attempts=(), run_process=run) == ({}, [], False)
    _, _, found = media_analyzer_io._run_mediainfo_json(
        SOURCE, TOOLS, attempts=(), verify_output=True, run_process=run,
    )
    assert found and called == [(["MediaInfo", "--Output=JSON", SOURCE], 60)]


def test_mkvtoolnix_fallback_uses_tracks_without_trusting_native_ids(monkeypatch):
    monkeypatch.setattr(media_analyzer_io, "tool_available", lambda _: False)
    monkeypatch.setattr(media_analyzer_mkv, "tool_available", lambda _: True)
    payload = {
        "container": {"type": "Matroska", "properties": {"duration": 42_000_000_000}},
        "tracks": [
            {"id": 0, "type": "video", "codec": "HEVC", "properties": {"pixel_dimensions": "3840x2160"}},
            {"id": 1, "type": "audio", "codec": "AAC", "properties": {"audio_channels": 2}},
            {"id": 2, "type": "subtitles", "codec": "SubRip/SRT", "properties": {"forced_track": True}},
        ],
    }

    def run(command, *, timeout, allow_error=False):
        assert timeout == 10
        if command[0] == TOOLS.ffprobe:
            return _result({"format": {"duration": "42"}, "streams": []})
        assert command == [TOOLS.mkvmerge, "-J", SOURCE] and allow_error
        return _result(payload, returncode=1)

    analysis = analyze_media_with_details(SOURCE, TOOLS, run_process=run)
    mi = analysis.media_info
    assert mi.duration_s == 42
    assert mi.primary_video.width == 3840
    assert not mi.ffmpeg_stream_indices_trusted
    assert all(stream.index < 0 for stream in (mi.primary_video, *mi.audio_streams, *mi.subtitle_streams))
    details = build_mediainfo_display_details(SOURCE, analysis=analysis)
    assert details.source == "MKVToolNix"
    assert details.audio_rows[0]["Kanäle"] == "Stereo"
    assert details.subtitle_rows[0]["Flags"] == "Forced"
    assert json.loads(details.raw_text) == payload


@pytest.mark.parametrize("aborted, exception", [(False, subprocess.TimeoutExpired), (True, AnalysisStoppedError)])
def test_owned_probe_timeout_is_retryable_but_abort_is_not(monkeypatch, aborted, exception):
    worker = SimpleNamespace(abort_requested=False)
    monkeypatch.setattr(owned_probe, "run_tool", lambda *a, **k: SimpleNamespace(
        timed_out=True, aborted=aborted, returncode=1,
    ))
    with pytest.raises(exception):
        owned_media_runner(worker)(["MediaInfo"], timeout=10)
