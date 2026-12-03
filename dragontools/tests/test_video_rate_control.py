import json
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from dragontools.core.models import AudioStream, MediaInfo, VideoStream
from dragontools.core.video_rate_control import VideoRateControl, plan_video_rate
from dragontools.rules.audio_plan import AudioTrackDecision
from dragontools.worker.encoder_args import _vid_args


def test_budget_uses_planned_audio_duration_and_conversion_bitrate():
    media = SimpleNamespace(primary_video=SimpleNamespace(duration_s=120), duration_s=130)
    copy = AudioStream(1, "deu", False, None, "eac3", 6, bitrate=640_000, duration_s=125)
    stereo = AudioStream(2, "eng", False, None, "dts", 6, bitrate=1_500_000)
    plan = [AudioTrackDecision(0, copy, False, "eac3", 6, 640_000),
            AudioTrackDecision(1, stereo, True, "aac", 2, 128_000)]
    expected = int((100 * 1024**2 * 8 * .98 - 640_000 * 125 - 128_000 * 120) // 120_000)
    assert VideoRateControl(100).average_video_kbps(media, plan) == expected
    assert VideoRateControl(100, 3000).average_video_kbps(media, plan) == 3000
    with pytest.raises(ValueError, match="keine Videobitrate"):
        VideoRateControl(2).average_video_kbps(media, plan)
    with pytest.raises(ValueError, match="Audiospur #1"):
        VideoRateControl(100).average_video_kbps(media, [AudioTrackDecision(0, copy, False, "eac3", 6, 0)])
    with pytest.raises(ValueError, match="Videolaufzeit"):
        VideoRateControl(100).average_video_kbps(SimpleNamespace(duration_s=0), [])


@pytest.mark.parametrize("codec,encoder,expected_average", [
    ("h264", "cpu", None), ("h265", "cpu", None), ("av1", "cpu", "2000k"),
    ("h264", "nvenc", "2000k"), ("h265", "nvenc", "2000k"), ("av1", "nvenc", "2000k"),
])
def test_peak_only_honors_the_request_and_picks_supported_rate_mode(codec, encoder, expected_average):
    opts = {"encoder": encoder, "video_peak_kbps": 2000, "video_buffer_kbit": 3000}
    args = _vid_args(codec, 24, "6" if codec == "av1" else "fast", opts)
    assert args[args.index("-maxrate:v") + 1] == "2000k"
    assert args[args.index("-bufsize:v") + 1] == "3000k"
    if expected_average:
        assert args[args.index("-b:v") + 1] == expected_average
        assert "-cq" not in args and "-crf" not in args
    else:
        assert args[args.index("-crf") + 1] == "24"
    assert "_target_video_kbps" not in opts


def test_svt_cbr_caps_the_average_and_keeps_film_grain_setting():
    options = {"encoder": "cpu", "output_size_target_mib": 10, "_target_video_kbps": 1400,
               "video_peak_kbps": 2000, "av1_film_grain": 8}
    args = _vid_args("av1", 24, "6", options)
    assert args[args.index("-b:v") + 1] == args[args.index("-maxrate:v") + 1] == "1400k"
    assert args[args.index("-bufsize:v") + 1] == "2800k"
    params = args[args.index("-svtav1-params") + 1].split(":")
    assert params == ["pred-struct=1", "mbr=0", "overshoot-pct=0", "film-grain=8", "film-grain-denoise=1"]
    assert "-svtav1-params" not in _vid_args("av1", 24, "p6", {"encoder": "nvenc", "av1_film_grain": 8})
    with pytest.raises(ValueError, match="CPU und NVENC"):
        _vid_args("h265", 24, "medium", {"encoder": "qsv", "video_peak_kbps": 2000})
    with pytest.raises(ValueError, match="Betapfaden"):
        plan_video_rate(None, {}, "mkv", "av1", options, pipeline="av1_dv")


@pytest.mark.parametrize("bitrate", [128_000, None])
def test_normal_workflow_uses_budget_with_the_same_audio_as_preview(tmp_path, monkeypatch, bitrate):
    from dragontools.core import rules_preview
    from dragontools.core.audio_rate_probe import estimate_audio_bitrates
    from dragontools.worker.converter_audio_args import build_planned_audio_args
    from dragontools.worker import workflow_planning_service
    from dragontools.worker.quality_target_service import AutomaticQualityTargetService
    from dragontools.worker.standard_pipeline_runner import StandardPipelineRunner
    from dragontools.worker.workflow_engine import WorkflowContext
    from dragontools.worker.workflow_models import PipelineExecutionRequest, WorkflowConfig
    from dragontools.worker.workflow_planning_service import WorkflowPlanningService

    source = tmp_path / "source.mkv"
    source.write_bytes(b"fixture")
    path = str(source)
    ffprobe = tmp_path / "ffprobe.exe"
    ffprobe.write_bytes(b"probe fingerprint")
    audio = AudioStream(1, "deu", False, None, "aac", 2, bitrate=bitrate)
    media = MediaInfo(path, [audio], [], [VideoStream(0, "h264", 640, 360)], duration_s=60)
    override = {"audio_mode": "custom", "audio_tracks": [{"index": 1, "mode": "custom", "codec": "copy"}]}
    opts = {"encoder": "cpu", "output_size_target_mib": 10, "quality_target_enabled": True}
    logger, runner = Mock(), Mock()
    packet_result = {"packets": [{"stream_index": 1, "size": "320", "duration_time": "0.020"}]}
    sample = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(packet_result)))
    rate_probe = partial(estimate_audio_bitrates, str(ffprobe), run_process=sample)
    tools = SimpleNamespace(ffmpeg="ffmpeg", ffprobe=str(ffprobe))
    preview_planner = Mock(wraps=rules_preview.compute_audio_track_plan)
    workflow_planner = Mock(wraps=workflow_planning_service.compute_audio_track_plan)
    monkeypatch.setattr(rules_preview, "compute_audio_track_plan", preview_planner)
    monkeypatch.setattr(workflow_planning_service, "compute_audio_track_plan", workflow_planner)
    commands = []
    pipeline = StandardPipelineRunner(tools=tools, codec="h264", crf=23, preset="fast", encoder_options=opts,
                                      progress_runner=lambda command, *_args: commands.append(command) or 124)
    encode = Mock()
    encode.prepare_encode_plan.side_effect = lambda *_, encoder_options, audio_plan, **_kw: SimpleNamespace(
        encoder_options=dict(encoder_options), crop=None, sn=["-sn"], vf_args=["-map", "0:0"],
        audio_args=build_planned_audio_args(logger, audio_plan), audio_input_args=[],
    )
    planning = WorkflowPlanningService(
        config=WorkflowConfig("h264", 23, "fast", "original", opts, False),
        runtime_state=SimpleNamespace(current_idx=1, total_count=1), logger=logger,
        pipeline_decision=SimpleNamespace(select_pipeline_context=lambda *_, **_kw: ("standard", "mkv")),
        encode_plan=encode, standard_pipeline=pipeline,
        output_paths=SimpleNamespace(resolve_output_path=lambda *_, **_kw: (tmp_path, str(tmp_path / "output.mkv"))),
        quality_target=AutomaticQualityTargetService(tools=tools, process_runner=runner,
                                                      metrics=Mock(), log=Mock(), is_aborted=lambda: False),
        audio_rate_probe=rate_probe,
    )
    ctx = WorkflowContext(path, analysis=media)
    preview = rules_preview.build_rules_preview(path, codec="h264", media_info=media, file_override=override,
                                                default_encoder_options=opts, audio_rate_probe=rate_probe, tools=tools)
    planning.build_plan(ctx, override)
    average = int((10 * 1024**2 * 8 * .98 - 128_000 * 60) // 60_000)
    assert f"{average} kbit/s" in preview["video_rate_details"][0]
    assert not ctx.quality_target_applied and "Bitratenmodus" in ctx.quality_target_reason
    assert not runner.mock_calls and not encode.prepare_geometry.called
    pipeline.execute(PipelineExecutionRequest.from_context(ctx, override))
    final, = commands
    assert final[final.index("-b:v") + 1] == f"{average}k" and "-crf" not in final
    assert final[final.index("-c:a:0") + 1] == "copy"
    assert "_target_video_kbps" not in opts
    assert sample.call_count == (1 if bitrate is None else 0)
    preview_planner.assert_called_once()
    workflow_planner.assert_called_once()
    assert ctx.expected_media_contract.audio_tracks[0].codec == "aac"


def test_missing_audio_bitrate_probe_uses_bounded_samples_and_selected_indices():
    from dragontools.core.audio_rate_probe import estimate_audio_bitrates

    payload = {"packets": [
        {"stream_index": 1, "size": "320", "duration_time": "0.020"},
        {"stream_index": 1, "size": "640", "duration_time": "0.040"},
        {"stream_index": 1, "size": "10", "duration_time": "N/A"},
        {"stream_index": 2, "size": "640", "duration_time": "0.020"},
    ]}
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload)))
    assert estimate_audio_bitrates("ffprobe", "input.mkv", 120, {1}, run_process=run) == {1: 128_000}
    command, = run.call_args.args
    assert command[command.index("-read_intervals") + 1] == "0.000%+2,60.000%+2,118.000%+2"
    assert run.call_args.kwargs["timeout"] == 5


def test_packet_samples_refresh_after_source_or_tool_changes(tmp_path):
    from dragontools.core.audio_rate_probe import estimate_audio_bitrates

    source = tmp_path / "source.mkv"
    tool = tmp_path / "ffprobe.exe"
    source.write_bytes(b"source")
    tool.write_bytes(b"tool")
    payload = {"packets": [
        {"stream_index": 1, "size": "320", "duration_time": "0.020"},
        {"stream_index": 2, "size": "640", "duration_time": "0.020"},
    ]}
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload)))
    probe = partial(estimate_audio_bitrates, str(tool), str(source), 60, run_process=run)
    assert probe({1}) == {1: 128_000}
    assert probe({2}) == {2: 256_000}
    assert run.call_count == 1
    source.write_bytes(b"changed source")
    assert probe({1, 2}) == {1: 128_000, 2: 256_000}
    tool.write_bytes(b"changed tool")
    assert probe({1}) == {1: 128_000}
    assert run.call_count == 3


def test_concurrent_packet_requests_use_one_probe(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from dragontools.core.audio_rate_probe import estimate_audio_bitrates

    source = tmp_path / "source.mkv"
    tool = tmp_path / "ffprobe.exe"
    source.write_bytes(b"source")
    tool.write_bytes(b"tool")
    entered, release = Event(), Event()
    payload = {"packets": [{"stream_index": 1, "size": "320", "duration_time": "0.020"}]}

    def run_process(*_args, **_kwargs):
        entered.set()
        assert release.wait(5)
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload))

    run = Mock(side_effect=run_process)
    sample = partial(estimate_audio_bitrates, str(tool), str(source), 60, {1}, run_process=run)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(sample)
        second = pool.submit(sample)
        try:
            assert entered.wait(5)
        finally:
            release.set()
        assert first.result(5) == second.result(5) == {1: 128_000}
    run.assert_called_once()


def test_video_rate_settings_roundtrip(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings
    from dragontools.core import settings_conversion as cfg
    from dragontools.gui import settings_dialog

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(settings_dialog, "QSettings", lambda *_: settings)
    monkeypatch.setattr(settings_dialog, "log_qsettings_changes", lambda *_, **__: None)
    dialog = settings_dialog.SettingsDialog(visible_sections=("quality_target", "video_rate"))
    qtbot.addWidget(dialog)
    assert dialog.video_rate_spins[cfg.SET_KEY_OUTPUT_SIZE_MIB].value() == 0
    dialog.video_rate_spins[cfg.SET_KEY_OUTPUT_SIZE_MIB].setValue(700)
    dialog.video_rate_spins[cfg.SET_KEY_VIDEO_PEAK_KBPS].setValue(3000)
    dialog.video_rate_spins[cfg.SET_KEY_VIDEO_BUFFER_KBIT].setValue(5000)
    dialog.video_rate_spins[cfg.SET_KEY_AV1_FILM_GRAIN].setValue(8)
    dialog.quality_target_min_sample_spin.setValue(92.5)
    dialog._save()
    reopened = settings_dialog.SettingsDialog(visible_sections=("quality_target", "video_rate"))
    qtbot.addWidget(reopened)
    assert [spin.value() for spin in reopened.video_rate_spins.values()] == [700, 3000, 5000, 8]
    assert reopened.quality_target_min_sample_spin.value() == 92.5


def test_quality_test_run_can_enable_file_size_target(qtbot):
    from dragontools.gui.quality_tester_run_dialog import _QualityRunDialog

    dialog = _QualityRunDialog({"encoder_options": {"output_size_target_mib": 700}})
    qtbot.addWidget(dialog)
    assert dialog.values()["encoder_options"]["output_size_target_mib"] == 700
    assert not dialog.quality_spin.isEnabled()
    dialog.encoder_combo.setCurrentIndex(dialog.encoder_combo.findData("qsv"))
    assert not dialog.size_target.isEnabled()
    assert dialog.quality_spin.isEnabled()
    assert "output_size_target_mib" not in dialog.values()["encoder_options"]
