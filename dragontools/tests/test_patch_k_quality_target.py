from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from dragontools.core.quality_target import QualityTargetConfig, adaptive_quality_search
from dragontools.worker.quality_target_integration import apply_automatic_quality_target
from dragontools.worker.quality_target_service import AutomaticQualityTargetService


def test_quality_target_config_normalizes_range_and_limits():
    cfg = QualityTargetConfig.from_encoder_options({
        "quality_target_enabled": True,
        "quality_target_vmaf": 105,
        "quality_target_samples": 99,
        "quality_target_sample_duration_s": 1,
        "quality_target_min": 35,
        "quality_target_max": 12,
        "quality_target_time_limit_s": 5000,
    })
    assert cfg.enabled is True
    assert cfg.target_vmaf == 100.0
    assert cfg.sample_count == 10
    assert cfg.sample_duration_s == 2.0
    assert (cfg.min_quality, cfg.max_quality) == (12, 35)
    assert cfg.time_limit_s == 3600


def test_quality_time_limit_settings_dialog_round_trip(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings
    from dragontools.core.settings_conversion import SET_KEY_QUALITY_TARGET_TIME_LIMIT
    from dragontools.gui import settings_dialog

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(settings_dialog, "QSettings", lambda *_: settings)
    monkeypatch.setattr(settings_dialog, "log_qsettings_changes", lambda *_, **__: None)
    dialog = settings_dialog.SettingsDialog(visible_sections=("quality_target",))
    qtbot.addWidget(dialog)
    assert dialog.quality_target_time_limit_spin.value() == 0
    dialog.quality_target_time_limit_spin.setValue(90)
    dialog._save()
    assert settings.value(SET_KEY_QUALITY_TARGET_TIME_LIMIT, type=int) == 90
    reopened = settings_dialog.SettingsDialog(visible_sections=("quality_target",))
    qtbot.addWidget(reopened)
    assert reopened.quality_target_time_limit_spin.value() == 90


def test_adaptive_search_returns_max_immediately_when_it_passes():
    calls = []
    selected, evaluations, met = adaptive_quality_search(
        min_quality=18,
        max_quality=30,
        target_vmaf=95.0,
        evaluate=lambda q: calls.append(q) or 96.0,
    )
    assert selected == 30
    assert met is True
    assert calls == [30]
    assert [item.quality for item in evaluations] == [30]


def test_adaptive_search_finds_highest_passing_integer():
    # Q25 = 95.1, Q26 = 94.4; gesucht ist damit exakt Q25.
    def score(q: int) -> float:
        return 100.0 - (q - 18) * 0.7

    selected, evaluations, met = adaptive_quality_search(
        min_quality=18,
        max_quality=30,
        target_vmaf=95.0,
        evaluate=score,
    )
    assert selected == 25
    assert met is True
    measured = {item.quality for item in evaluations}
    assert 18 in measured and 30 in measured and 25 in measured


def test_adaptive_search_fails_closed_when_even_minimum_misses_target():
    selected, _evaluations, met = adaptive_quality_search(
        min_quality=18,
        max_quality=30,
        target_vmaf=99.0,
        evaluate=lambda _q: 97.0,
    )
    assert selected is None
    assert met is False


def test_quality_option_mapping_is_encoder_specific():
    base = {"encoder": "nvenc", "cq": 23}
    assert AutomaticQualityTargetService.options_for_quality(base, 26)["cq"] == 26
    assert AutomaticQualityTargetService.options_for_quality({"encoder": "qsv"}, 24)["q"] == 24
    assert AutomaticQualityTargetService.options_for_quality({"encoder": "amf"}, 21)["qp"] == 21
    assert AutomaticQualityTargetService.options_for_quality({"encoder": "cpu"}, 20)["crf"] == 20
    assert base["cq"] == 23  # Eingabe darf nicht mutiert werden.


class _NoopRunner:
    def run(self, *_args, **_kwargs):
        raise AssertionError("Runner darf in diesem Test nicht aufgerufen werden")


class _NoopMetrics:
    pass


def _service(*, log=None):
    return AutomaticQualityTargetService(
        tools=SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe"),
        process_runner=_NoopRunner(),
        metrics=_NoopMetrics(),
        log=log or (lambda *_args: None),
        is_aborted=lambda: False,
    )


def test_hdr_source_skips_automatic_target_and_keeps_fixed_value():
    service = _service()
    media = SimpleNamespace(is_hdr=True, has_dv=False, has_hdrplus=False, duration_s=100.0, primary_video=None)
    result = service.resolve(
        input_path="movie.mkv",
        media_info=media,
        codec="h265",
        fixed_quality=23,
        preset="p6",
        encoder_options={"encoder": "nvenc", "quality_target_enabled": True},
        scale_mode="original",
    )
    assert result.attempted is True
    assert result.applied is False
    assert "HDR" in result.reason



def test_unknown_duration_skips_search_fail_closed():
    service = _service()
    media = SimpleNamespace(is_hdr=False, has_dv=False, has_hdrplus=False, duration_s=0.0, primary_video=None)
    result = service.resolve(
        input_path="movie.mkv", media_info=media, codec="h265", fixed_quality=23, preset="medium",
        encoder_options={"encoder": "cpu", "quality_target_enabled": True}, scale_mode="original",
    )
    assert result.attempted is True
    assert result.applied is False
    assert "laufzeit" in result.reason.casefold()


def test_service_binary_search_applies_measured_quality(monkeypatch):
    logs = []
    service = _service(log=lambda msg, level="info": logs.append((level, msg)))
    media = SimpleNamespace(is_hdr=False, has_dv=False, has_hdrplus=False, duration_s=1800.0, primary_video=None)

    monkeypatch.setattr(service, "_encode_segment", lambda **_kwargs: None)

    def fake_measure(_input, output_path, _segment, _source_video_index, _geometry_filters):
        q = int(output_path.split("q")[-1].split("_")[0])
        return 100.0 - (q - 18) * 0.7

    monkeypatch.setattr(service, "_measure_vmaf", fake_measure)
    result = service.resolve(
        input_path="movie.mkv",
        media_info=media,
        codec="h265",
        fixed_quality=23,
        preset="p6",
        encoder_options={
            "encoder": "nvenc",
            "cq": 23,
            "quality_target_enabled": True,
            "quality_target_vmaf": 95.0,
            "quality_target_samples": 3,
            "quality_target_sample_duration_s": 10,
            "quality_target_min": 18,
            "quality_target_max": 30,
        },
        scale_mode="original",
    )
    assert result.applied is True
    assert result.selected_quality == 25
    assert result.selected_vmaf is not None and result.selected_vmaf >= 95.0
    assert any("CQ 25" in message for _level, message in logs)


def test_staged_search_rejects_high_average_with_one_weak_sample(monkeypatch):
    service = _service()
    measured = []

    def encode(*, quality, segment, **_kwargs):
        measured.append((quality, segment.start_s))

    def score(*_args):
        quality = measured[-1][0]
        return 88.0 if quality == 30 else 97.0

    monkeypatch.setattr(service, "_encode_segment", encode)
    monkeypatch.setattr(service, "_measure_vmaf", score)
    result = service.resolve(
        input_path="source.mkv", media_info=SimpleNamespace(duration_s=120), codec="h265",
        fixed_quality=23, preset="fast", scale_mode="original",
        encoder_options={"quality_target_enabled": True, "quality_target_samples": 3,
                         "quality_target_min": 29, "quality_target_max": 30, "quality_target_min_sample_vmaf": 90},
    )
    assert result.applied and result.selected_quality == 29
    assert [quality for quality, _ in measured] == [30, 29, 29, 29]
    rejected = next(item for item in result.evaluations if item.quality == 30)
    assert not rejected.complete and rejected.segment_scores == (88.0,)


def test_staged_search_bounds_the_mean_without_a_sample_floor():
    from dragontools.core.quality_target import staged_quality_evaluation

    visited = []
    evaluation = staged_quality_evaluation(25, QualityTargetConfig(), [1, 2, 3],
                                           lambda _, index, segment: visited.append(index) or 80.0)
    assert visited == [1]
    assert not evaluation.complete


def test_auto_search_measures_the_primary_video_at_an_encodable_value():
    from dragontools.worker.quality_metrics_service import QualityMetricsService

    calls = []

    def run(command, *, label):
        calls.append(command)
        return 0, "", "VMAF score: 98.000"

    runner = SimpleNamespace(run=run)
    service = AutomaticQualityTargetService(
        tools=SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe"),
        process_runner=runner, metrics=QualityMetricsService(ffmpeg="ffmpeg", process_runner=runner),
        log=lambda *_: None, is_aborted=lambda: False,
    )
    result = service.resolve(
        input_path="source.mkv", media_info=SimpleNamespace(duration_s=2, primary_video=SimpleNamespace(index=3)),
        codec="h265", fixed_quality=23, preset="fast",
        encoder_options={"encoder": "cpu", "quality_target_enabled": True, "quality_target_max": 63},
        scale_mode="original",
    )
    encode, measure = calls
    assert encode[encode.index("-map") + 1] == "0:3"
    assert measure[measure.index("-filter_complex") + 1].startswith("[0:3]")
    assert result.applied and result.selected_quality == 51


def test_budget_expires_during_measurement_and_keeps_fixed_quality(monkeypatch):
    from dragontools.worker import quality_process_runner as process
    from dragontools.worker.quality_metrics_service import QualityMetricsService

    elapsed = [0]
    limits = []
    monkeypatch.setattr(process, "monotonic", lambda: elapsed[0])

    def run_tool(command, *, absolute_deadline, **_kwargs):
        limits.append(absolute_deadline)
        elapsed[0] += 6
        return SimpleNamespace(
            aborted=False, timed_out=elapsed[0] >= absolute_deadline if absolute_deadline is not None else False,
            ok=True, returncode=0, stdout="", stderr="VMAF score: 98.000",
        )

    monkeypatch.setattr(process, "run_tool", run_tool)
    runner = process.QualityProcessRunner(worker=None, log=lambda _: None, prefix="Test")
    service = AutomaticQualityTargetService(
        tools=SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe"),
        process_runner=runner, metrics=QualityMetricsService(ffmpeg="ffmpeg", process_runner=runner),
        log=lambda *_: None, is_aborted=lambda: False,
    )
    result = service.resolve(
        input_path="source.mkv", media_info=SimpleNamespace(duration_s=2),
        codec="h265", fixed_quality=23, preset="fast",
        encoder_options={"quality_target_enabled": True, "quality_target_time_limit_s": 10},
        scale_mode="original",
    )
    assert limits == [10, 10]
    assert result.attempted and not result.applied
    assert result.selected_quality is None and not result.evaluations
    assert "Zeitlimit von 10s" in result.reason
    runner.run(["ffmpeg"], label="Auftrag nach der Suche")
    assert limits[-1] is None


def test_workflow_integration_updates_only_current_effective_settings():
    class Service:
        @staticmethod
        def resolve(**_kwargs):
            return SimpleNamespace(
                attempted=True, applied=True, selected_quality=25,
                selected_vmaf=95.4, reason="Ziel erreicht",
            )

        @staticmethod
        def options_for_quality(options, value):
            data = dict(options); data["cq"] = value; return data

    ctx = SimpleNamespace(
        strip_only=False,
        input_path="a.mkv",
        analysis=SimpleNamespace(),
        effective_codec="h265",
        effective_crf=23,
        effective_preset="p6",
        effective_encoder_options={"encoder": "nvenc", "cq": 23},
        effective_scale_mode="original",
    )
    apply_automatic_quality_target(ctx, Service())
    assert ctx.effective_crf == 25
    assert ctx.effective_encoder_options["cq"] == 25
    assert ctx.quality_target_applied is True
    assert ctx.quality_target_vmaf == 95.4


def test_workflow_integration_keeps_fixed_value_when_target_not_applied():
    class Service:
        @staticmethod
        def resolve(**_kwargs):
            return SimpleNamespace(
                attempted=True, applied=False, selected_quality=None,
                selected_vmaf=None, reason="nicht erreichbar",
            )

    ctx = SimpleNamespace(
        strip_only=False, input_path="a.mkv", analysis=SimpleNamespace(),
        effective_codec="h265", effective_crf=23, effective_preset="medium",
        effective_encoder_options={"encoder": "cpu"}, effective_scale_mode="original",
    )
    apply_automatic_quality_target(ctx, Service())
    assert ctx.effective_crf == 23
    assert ctx.effective_encoder_options == {"encoder": "cpu"}
    assert ctx.quality_target_applied is False
    assert ctx.quality_target_reason == "nicht erreichbar"


@pytest.mark.parametrize(
    ("crop", "scale_mode", "imax", "expected_filters"),
    [
        (None, "original", False, ()),
        ("crop=1280:801:0:79", "original", False, ("crop=1280:802:0:78",)),
        ("crop=1280:800:0:80", "480p", False, ("crop=1280:800:0:80", r"scale=-2:min(480\,ih)")),
        (None, "480p", False, (r"scale=-2:min(480\,ih)",)),
        ("crop=1280:800:0:80", "480p", True, (r"scale=-2:min(480\,ih)",)),
    ],
)
def test_workflow_uses_one_geometry_for_vmaf_reference_test_encode_and_final_encode(
    tmp_path, crop, scale_mode, imax, expected_filters,
):
    from dragontools.core.models import MediaInfo, VideoStream
    from dragontools.worker.converter_video_filter_args import base_vf_args
    from dragontools.worker.encode_plan_service import EncodePlanService
    from dragontools.worker.quality_metrics_service import QualityMetricsService
    from dragontools.worker.standard_pipeline_runner import StandardPipelineRunner
    from dragontools.worker.workflow_engine import WorkflowContext
    from dragontools.worker.workflow_models import PipelineExecutionRequest, WorkflowConfig
    from dragontools.worker.workflow_planning_service import WorkflowPlanningService

    calls = []

    def record(command, *, label):
        calls.append(command)
        return 0, "", "VMAF score: 98.000"

    logger = Mock()
    options = {"encoder": "cpu", "quality_target_enabled": True, "quality_target_max": 26}
    tools = SimpleNamespace(ffmpeg="ffmpeg")
    detect_crop = Mock(return_value=crop)
    runner = SimpleNamespace(run=record)
    stream_args = Mock()
    stream_args.sub_args.return_value = None, ["-sn"]
    stream_args.audio_args.return_value = ["-an"]
    stream_args.audio_input_args.return_value = []
    stream_args.build_vf_args.side_effect = lambda _src, _dst, _media, _sub, pre_filters, post_filters: base_vf_args(
        pre_filters, post_filters,
    )
    encode_plan = EncodePlanService(
        encoder_options=options, scale_mode=scale_mode, detect_imax_auto=Mock(return_value=False),
        detect_crop=detect_crop, probe_duration_ms=Mock(return_value=2000),
        stream_args_helper=stream_args, log=Mock(), logger=logger,
    )
    standard = StandardPipelineRunner(
        tools=tools, codec="h264", crf=23, preset="fast", encoder_options=options,
        progress_runner=lambda command, *_args: calls.append(command) or 124,
    )
    quality_target = AutomaticQualityTargetService(
        tools=tools, process_runner=runner, metrics=QualityMetricsService(ffmpeg="ffmpeg", process_runner=runner),
        log=Mock(), is_aborted=lambda: False,
    )
    workflow = WorkflowPlanningService(
        config=WorkflowConfig("h264", 23, "fast", scale_mode, options, False),
        runtime_state=SimpleNamespace(current_idx=1, total_count=1), logger=logger,
        pipeline_decision=SimpleNamespace(select_pipeline_context=lambda *_args, **_kw: ("standard", "mkv")),
        output_paths=SimpleNamespace(resolve_output_path=lambda *_args, **_kw: (tmp_path, str(tmp_path / "out.mkv"))),
        encode_plan=encode_plan, standard_pipeline=standard, quality_target=quality_target,
    )
    source = str(tmp_path / "source.mkv")
    ctx = WorkflowContext(source, analysis=MediaInfo(
        path=source, audio_streams=[], subtitle_streams=[],
        video_streams=[VideoStream(0, "h264", 1280, 960)], duration_s=2.0,
    ))

    workflow.build_plan(ctx, {"imax": imax})
    standard.execute(PipelineExecutionRequest.from_context(ctx, {}))

    trial, measurement, final = calls
    expected_chain = ",".join(expected_filters)
    if expected_chain:
        assert trial[trial.index("-vf") + 1] == final[final.index("-vf") + 1] == expected_chain
    else:
        assert "-vf" not in trial and "-vf" not in final
    reference = ",".join(("setpts=PTS-STARTPTS", *expected_filters, "format=yuv420p"))
    assert measurement[measurement.index("-filter_complex") + 1].startswith(f"[0:0]{reference}[ref];")
    assert final[final.index("-crf") + 1] == trial[trial.index("-crf") + 1] == "26"
    assert ctx.quality_target_vmaf == 98.0
    assert detect_crop.call_count == (0 if imax else 1)
