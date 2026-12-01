from dataclasses import replace
from types import SimpleNamespace

import pytest

from dragontools.core import media_analyzer
from dragontools.core.mediainfo_probe_settings import DEFAULT_MEDIAINFO_PROBES
from dragontools.core.models import MediaInfo, VideoStream


@pytest.fixture
def source(tmp_path, monkeypatch):
    path = tmp_path / "source.mkv"
    path.write_bytes(b"media")
    ffprobe = tmp_path / "ffprobe.exe"
    ffprobe.write_bytes(b"tool")
    tools = SimpleNamespace(ffprobe=str(ffprobe))
    state = SimpleNamespace(plan=DEFAULT_MEDIAINFO_PROBES, warnings=[], calls=[], rewrite=False)

    def analyze(file_path, _tools, *, on_probe, run_process, _probe_plan):
        state.calls.append(_probe_plan)
        info = MediaInfo(
            file_path, [], [], [VideoStream(0, "h264", 128, 72)],
            analysis_warnings=list(state.warnings),
        )
        result = media_analyzer.MediaAnalysis(info, {}, {"streams": [{"index": 0}]}, {})
        if on_probe is not None:
            on_probe(result)
        if state.rewrite:
            path.write_bytes(b"changed during analysis")
            state.rewrite = False
        return result

    monkeypatch.setattr(media_analyzer, "read_mediainfo_probe_settings", lambda: state.plan)
    monkeypatch.setattr(media_analyzer, "analyze_media_with_details", analyze)
    return str(path), tools, state, path, ffprobe


def test_queue_analysis_is_shared_with_details_and_job_without_sharing_mutable_data(source):
    from dragontools.gui.media_info_dialog import analyze_media_with_details
    from dragontools.worker.media_analysis_service import MediaAnalysisService
    from dragontools.worker.queue_pipeline_preview import analyze_media

    file_path, tools, state, *_ = source
    queue_media = analyze_media(file_path, tools)
    queue_media.video_streams.clear()
    details = analyze_media_with_details(file_path, tools)
    details.ffprobe_json["streams"].clear()
    details.media_info.primary_video.width = 640

    worker = MediaAnalysisService(tools=tools, probe_duration_ms=lambda _: None, log=lambda *_: None)
    job_media, _, _ = worker.analyze(file_path)

    assert len(state.calls) == 1
    assert job_media.primary_video.width == 128
    assert analyze_media_with_details(file_path, tools).ffprobe_json["streams"] == [{"index": 0}]


def test_file_tool_and_probe_settings_changes_each_trigger_a_new_analysis(source):
    file_path, tools, state, path, ffprobe = source
    analyze = media_analyzer.analyze_source_media
    analyze(file_path, tools)
    path.write_bytes(b"new source")
    analyze(file_path, tools)
    ffprobe.write_bytes(b"new tool")
    analyze(file_path, tools)
    state.plan = replace(state.plan, mediainfo_first=True)
    analyze(file_path, tools)
    analyze(file_path, tools)
    assert len(state.calls) == 4
    assert state.calls[-1].mediainfo_first


def test_warned_and_changed_in_flight_analyses_are_retried(source):
    file_path, tools, state, *_ = source
    state.warnings = ["probe timeout"]
    analyze = media_analyzer.analyze_source_media
    analyze(file_path, tools)
    state.warnings.clear()
    state.rewrite = True
    analyze(file_path, tools)
    analyze(file_path, tools)
    analyze(file_path, tools)
    assert len(state.calls) == 3
