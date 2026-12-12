from __future__ import annotations

import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from dragontools.core.comfyui_hdr_models import RTX_VIDEO_HDR_PROFILE, builtin_workflow_for_profile
from dragontools.core.comfyui_workflow import bind_post_hdr_filters, post_hdr_filters_available
from dragontools.worker.comfyui_hdr_geometry import hdr_scale_filters, plan_comfyui_geometry, plan_hdr_text_overlay
from dragontools.worker.dv81_generation_service import _video_format
from dragontools.worker.encode_geometry_plan import EncodeGeometry
from dragontools.worker.encoder_args import _scale


@pytest.mark.parametrize(("mode", "processing"), [
    ("performance", (1920, 1080)), ("balanced", (2560, 1440)), ("maximum", (3840, 2160)),
])
def test_4k_processing_resolution_is_separate_from_final_size(mode, processing):
    video = SimpleNamespace(width=3840, height=2160, sample_aspect_ratio="1:1")
    geometry = plan_comfyui_geometry(video, EncodeGeometry(scale=_scale("1080p")), "1080p",
                                    {"comfyui_hdr_resolution_mode": mode})
    assert geometry.processing == processing
    assert geometry.output == (1920, 1080)
    assert geometry.display_aspect == Fraction(16, 9)
    assert bool(geometry.post_filters) == (mode != "performance")
    if mode == "maximum":
        assert geometry.pre_scale is None


@pytest.mark.parametrize(("scale_mode", "final_size"), [
    ("original", (2880, 2304)), ("4k", (2700, 2160)), ("1080p", (1350, 1080)),
    ("1080p_fit", (1350, 1080)), ("720p", (900, 720)), ("480p", (600, 480)),
])
def test_anamorphic_source_keeps_display_aspect(scale_mode, final_size):
    video = SimpleNamespace(width=2880, height=2304, sample_aspect_ratio="64:45")
    plan = plan_comfyui_geometry(video, EncodeGeometry(scale=_scale(scale_mode)), scale_mode,
                                 {"comfyui_hdr_resolution_mode": "balanced", "comfyui_hdr_resolution_height": 1080})
    assert plan.output == final_size
    assert plan.display_aspect == Fraction(16, 9)
    assert all(working >= final for working, final in zip(plan.processing, final_size))
    assert all(working <= source for working, source in zip(plan.processing, plan.source))


def test_crop_precedes_maximum_and_fit_uses_final_width_limit():
    video = SimpleNamespace(width=3840, height=2160)
    crop = "crop=3840:1600:0:280"
    result = plan_comfyui_geometry(video, EncodeGeometry(crop, _scale("1080p_fit")), "1080p_fit",
                                   {"comfyui_hdr_resolution_mode": "maximum"})
    assert result.processing == (3840, 1600)
    assert result.output == (1920, 800)
    assert result.display_aspect == Fraction(12, 5)


def test_bridge_and_custom_workflow_must_advertise_post_hdr_support():
    node = "DragonRTXVideoHDRConvert"
    builtin = builtin_workflow_for_profile(RTX_VIDEO_HDR_PROFILE)
    assert not post_hdr_filters_available({node: {"input": {"optional": {}}}}, (node,))
    assert post_hdr_filters_available({node: {"input": {"optional": {"post_hdr_filters_json": []}}}}, (node,))
    with pytest.raises(ValueError, match="eigene Video-Workflow"):
        bind_post_hdr_filters(builtin, builtin=False)
    bind_post_hdr_filters(builtin, builtin=True)
    assert builtin["1"]["inputs"]["post_hdr_filters_json"] == "{{POST_HDR_FILTERS_JSON}}"


def test_unset_sar_and_explicit_square_pixels_match_during_metadata_remux():
    assert _video_format({}) == _video_format({"sample_aspect_ratio": "1:1"})
    assert _video_format({}) != _video_format({"sample_aspect_ratio": "64:45"})


def _raw_hdr_filter(pixels, input_size, output_size, filter_args):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or " zscale " not in subprocess.check_output([ffmpeg, "-filters"], text=True, errors="replace"):
        pytest.skip("FFmpeg mit zscale fehlt")
    result = subprocess.check_output([
        ffmpeg, "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb48le", "-video_size", input_size,
        "-color_range", "pc", "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-i", "pipe:0",
        *filter_args, "-frames:v", "1", "-f", "rawvideo", "pipe:1",
    ], input=pixels)
    luma = result[:output_size[0] * output_size[1] * 2]
    return [int.from_bytes(luma[offset:offset + 2], "little") for offset in range(0, len(luma), 2)]


def test_real_linear_resize_preserves_uniform_pq_levels_and_averages_light():
    filters = ["-vf", ",".join(hdr_scale_filters((8, 8)))]
    grey = (32768).to_bytes(2, "little") * 3
    assert set(_raw_hdr_filter(grey * (16 * 16), "16x16", (8, 8), filters)) <= {501, 502, 503}
    peak = (49152).to_bytes(2, "little") * 3
    alternating = (bytes(6) + peak) * (8 * 16)
    actual = _raw_hdr_filter(alternating, "16x16", (8, 8), filters)[4 * 8 + 4]
    # 0.75 PQ is approximately 983 nits. Half the light encodes near 0.676 PQ,
    # far above the arithmetic average of the two PQ codes (0.375).
    assert 644 < actual < 673


def test_real_post_hdr_subtitles_keep_hdr_background_and_bounded_white(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("burn.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nSubtitle test\n", encoding="utf-8")
    video = SimpleNamespace(width=640, height=360)
    base = plan_comfyui_geometry(video, EncodeGeometry(), "original", {"comfyui_hdr_resolution_mode": "maximum"})
    geometry = plan_hdr_text_overlay(base, "subtitles='burn.srt':force_style='FontSize=30'", False, None)
    result = _raw_hdr_filter(bytes(640 * 360 * 6), "640x360", (640, 360),
                             ["-filter_complex", geometry.post_graph, "-map", "[vout]"])
    assert min(result) == 64
    assert 455 < max(result) < 520
