from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event, get_ident
from types import SimpleNamespace

import pytest

from dragontools.core import media_analyzer, source_analysis_cache
from dragontools.core.media_analyzer_io import AnalysisStoppedError
from dragontools.core.mediainfo_probe_settings import DEFAULT_MEDIAINFO_PROBES
from dragontools.core.models import MediaInfo, VideoStream


@pytest.fixture
def source(tmp_path, monkeypatch):
    path = tmp_path / "source.mkv"
    path.write_bytes(b"media")
    ffprobe = tmp_path / "ffprobe.exe"
    ffprobe.write_bytes(b"tool")
    tools = SimpleNamespace(ffprobe=str(ffprobe))
    state = SimpleNamespace(plan=DEFAULT_MEDIAINFO_PROBES, warnings=[], calls=[], rewrite=False,
                            before_probe=None)

    def analyze(file_path, _tools, *, on_probe, run_process, _probe_plan, _wants_preliminary):
        state.calls.append(_probe_plan)
        width = 256 if path.read_bytes() == b"changed during analysis" else 128
        if state.before_probe is not None:
            state.before_probe()
        info = MediaInfo(
            file_path, [], [], [VideoStream(0, "h264", width, 72)],
            analysis_warnings=list(state.warnings),
        )
        result = media_analyzer.MediaAnalysis(info, {}, {"streams": [{"index": 0}]}, {})
        if on_probe is not None and (_wants_preliminary is None or _wants_preliminary()):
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


def test_preliminary_callback_cannot_change_final_probe_data(source):
    file_path, tools, *_ = source

    def display(preliminary):
        preliminary.ffprobe_json["streams"].clear()
        preliminary.media_info.video_streams.clear()

    details = media_analyzer.analyze_source_with_details(file_path, tools, on_probe=display)

    assert details.ffprobe_json["streams"] == [{"index": 0}]
    assert details.media_info.primary_video.width == 128


def test_preflight_batch_probes_survive_same_order_conversion_and_source_change(source):
    from dragontools.core.batch_preflight import build_batch_preflight_rows
    from dragontools.worker.media_analysis_service import MediaAnalysisService

    _, tools, state, first, _ = source
    paths = []
    for index in range(100):
        path = first.with_name(f"batch-{index}.mkv")
        path.write_bytes(b"media")
        paths.append(str(path))

    def preview(path, **_):
        media_analyzer.analyze_source_media(path, tools)
        return {}

    build_batch_preflight_rows(paths, preview_builder=preview)
    worker = MediaAnalysisService(tools=tools, probe_duration_ms=lambda _: None, log=lambda *_: None)
    assert len(state.calls) == 100
    for path in paths:
        worker.analyze(path)
    assert len(state.calls) == 100

    first_batch_file = first.with_name("batch-0.mkv")
    first_batch_file.write_bytes(b"updated")
    worker.analyze(str(first_batch_file))
    assert len(state.calls) == 101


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


@pytest.fixture
def joined_probe(monkeypatch):
    joined = Event()
    wait = source_analysis_cache._SourceProbe.wait

    def mark_joined(probe, on_probe, is_cancelled):
        joined.set()
        return wait(probe, on_probe, is_cancelled)

    monkeypatch.setattr(source_analysis_cache._SourceProbe, "wait", mark_joined)
    return joined


@pytest.mark.parametrize("with_warning", [False, True])
def test_concurrent_queue_and_mediainfo_share_one_probe(source, joined_probe, with_warning):
    from dragontools.gui.media_info_dialog import analyze_media_with_details
    from dragontools.worker.queue_pipeline_preview import analyze_media

    path, tools, state, *_ = source
    if with_warning:
        state.warnings = ["probe timeout"]
    started, release = Event(), Event()
    preliminary = []

    def pause():
        started.set()
        assert release.wait(5)

    def details():
        caller = get_ident()

        def display(result):
            assert get_ident() == caller
            preliminary.append(result)
            result.ffprobe_json["streams"].clear()
            result.media_info.video_streams.clear()

        return analyze_media_with_details(path, tools, on_probe=display)

    state.before_probe = pause
    with ThreadPoolExecutor(max_workers=2) as pool:
        queued = pool.submit(analyze_media, path, tools)
        assert started.wait(5)
        dialog = pool.submit(details)
        try:
            assert joined_probe.wait(5)
        finally:
            release.set()
        assert queued.result(timeout=5).primary_video.width == 128
        assert dialog.result(timeout=5).ffprobe_json["streams"] == [{"index": 0}]

    assert len(preliminary) == 1
    assert len(state.calls) == 1
    analyze_media(path, tools)
    assert len(state.calls) == 1 + with_warning


def test_cancelled_waiter_leaves_the_running_probe_available(source, joined_probe):
    path, tools, state, *_ = source
    analyze = media_analyzer.analyze_source_media
    started, cancelled, release = Event(), Event(), Event()

    def pause():
        started.set()
        assert release.wait(5)

    state.before_probe = pause
    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(analyze, path, tools)
        assert started.wait(5)
        waiter = pool.submit(analyze, path, tools, is_cancelled=cancelled.is_set)
        try:
            assert joined_probe.wait(5)
            cancelled.set()
            with pytest.raises(AnalysisStoppedError):
                waiter.result(timeout=5)
            assert not owner.done()
        finally:
            release.set()
        assert owner.result(timeout=5).primary_video.width == 128
    assert len(state.calls) == 1


@pytest.mark.parametrize("owner_stops", [False, True])
def test_joined_request_retries_when_owner_fails_or_source_changes(source, joined_probe, owner_stops):
    path, tools, state, _, _ = source
    analyze = media_analyzer.analyze_source_media
    started, release = Event(), Event()

    def pause_once():
        started.set()
        assert release.wait(5)
        if owner_stops:
            raise AnalysisStoppedError("owner aborted")
        state.rewrite = True

    def first_probe():
        state.before_probe = None
        pause_once()

    state.before_probe = first_probe
    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(analyze, path, tools)
        assert started.wait(5)
        waiter = pool.submit(analyze, path, tools)
        try:
            assert joined_probe.wait(5)
        finally:
            release.set()
        if owner_stops:
            with pytest.raises(AnalysisStoppedError, match="owner aborted"):
                owner.result(timeout=5)
        else:
            assert owner.result(timeout=5).primary_video.width == 256
        assert waiter.result(timeout=5).primary_video.width == (128 if owner_stops else 256)
    assert len(state.calls) == 2
