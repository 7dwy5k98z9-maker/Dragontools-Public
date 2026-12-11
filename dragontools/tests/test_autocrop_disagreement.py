from types import SimpleNamespace

import pytest

from dragontools.worker.autocrop_review import AutoCropReviewRequired
from dragontools.worker.converter_detection import ConverterDetectionHelper
from dragontools.worker.encode_plan_service import EncodePlanService
from dragontools.rules.subtitle_plan_service import compute_subtitle_plan_service
from dragontools.rules.subtitle_storage import mkv_internal_subtitle_streams
from dragontools.core.models import SubtitleStream


@pytest.mark.parametrize("policy, expected, imax", [
    ("protect", None, False),
    ("majority", "crop=1920:800:0:140", False),
    ("imax", None, True),
    ("manual", None, False),
])
def test_crop_disagreement_uses_one_vote_per_window(tmp_path, policy, expected, imax):
    source = tmp_path / "source.mkv"
    source.touch()
    logs = SimpleNamespace(info=lambda *_: None)
    tool_worker = SimpleNamespace(tools=SimpleNamespace(ffmpeg="ffmpeg"), _logger=logs, log=lambda *_: None)
    crops = iter(("crop=1920:800:0:140", "crop=1920:1080:0:0\n" * 25, "crop=1920:800:0:140"))
    detection = ConverterDetectionHelper(tool_worker, probe_runner=lambda *_: SimpleNamespace(
        returncode=0, stdout="", stderr=next(crops),
    ))
    planner = EncodePlanService(
        encoder_options=dict(autocrop_mode="multi", autocrop_disagreement=policy, autocrop_probe_start_s=0,
                             autocrop_probe_interval_s=60, autocrop_probe_duration_s=3),
        scale_mode="original", detect_imax_auto=lambda *_: False, detect_crop=detection.detect_crop,
        probe_duration_ms=lambda *_: 150000, stream_args_helper=None, log=lambda *_: None,
        logger=logs, allow_crop_review=lambda: True,
    )
    media = SimpleNamespace(primary_video=SimpleNamespace(width=1920, height=1080))
    if policy == "manual":
        with pytest.raises(AutoCropReviewRequired) as exc:
            planner.prepare_geometry(str(source), media, "standard", {})
        assert len(exc.value.samples) == 3 and len(exc.value.choices()) == 2
        return
    geometry = planner.prepare_geometry(str(source), media, "standard", {})
    assert geometry.crop == expected
    assert geometry.preserve_forced is imax


def test_autocrop_imax_keeps_forced_pgs_inside_mkv_even_with_sidecar_policy():
    subtitle = SubtitleStream(index=1, codec="hdmv_pgs_subtitle", language="de", title="Forced", forced=True)
    rules = {"pgs_original_storage": "sidecar"}
    plan = compute_subtitle_plan_service([subtitle], file_override={"_autocrop_keep_forced": True},
                                         subtitle_rules=rules, container="mkv")
    assert plan.burn_sub is None
    internal = mkv_internal_subtitle_streams(plan.keep_streams, subtitle_rules=rules, keep_forced=True)
    assert [stream.index for stream in internal] == [1]
