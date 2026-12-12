from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from dragontools.core.models import MediaInfo, VideoStream
from dragontools.core.sdr_hdr_enhancement import decide_sdr_hdr_enhancement
from dragontools.core.video_color import (
    BT709_LIMITED, COLOR_PRESETS, HDR10_LIMITED, ColorSignal, VideoColorEvidence,
    collect_color_evidence, color_output_args, set_color_params, zscale_sdr,
)
from dragontools.worker import video_color_planning
from dragontools.worker.color_sample_analysis import ColorSampleReport, _candidate_signals, _rank
from dragontools.worker.color_sample_scoring import ColorCandidateScore
from dragontools.worker.hdr10_color import hdr10_output_args, hlg_output_args
from dragontools.worker.media_contract_types import ExpectedMediaContract
from dragontools.worker.output_contract_video import evaluate_video_contract
from dragontools.worker.standard_pipeline_runner import _comfyui_display_aspect


EMPTY = ColorSignal()


def _media(signal=BT709_LIMITED, *, hdr=None, conflict=EMPTY, depth=10):
    evidence = VideoColorEvidence(signal, conflict, EMPTY, bit_depth=depth, hdr_format=hdr)
    video = VideoStream(0, "hevc", 2880, 2304, hdr_format=hdr, bit_depth=depth, color_space=signal.matrix,
        color_transfer=signal.transfer, color_primaries=signal.primaries, frame_rate="25/1", frame_rate_mode="CFR",
        color_evidence=evidence, sample_aspect_ratio="64:45")
    return MediaInfo("demo.mkv", [], [], [video], duration_s=3600, color_range=signal.range, matrix_coefficients=signal.matrix,
        transfer_characteristics=signal.transfer, is_hdr=bool(hdr))


@pytest.mark.parametrize("name", ["pal", "ntsc", "bt709", "bt709_full", "bt2020", "bt2020_cl"])
def test_sdr_interpretations_keep_complete_color_evidence(name):
    signal = COLOR_PRESETS[name][1]
    evidence = _media(signal).primary_video.color_evidence
    assert evidence.state == "definiert"
    assert evidence.agreed == signal
    assert not evidence.hdr_evidence


@pytest.mark.parametrize("depth", [8, 10])
def test_bit_depth_does_not_make_sdr_hdr(depth):
    media = _media(depth=depth)
    assert media.primary_video.color_evidence.bit_depth == depth
    assert not media.primary_video.color_evidence.hdr_evidence


@pytest.mark.parametrize("hdr,signal", [("hdr10", HDR10_LIMITED), ("hdr10plus", HDR10_LIMITED),
    ("dolby_vision", HDR10_LIMITED), ("hlg", replace(HDR10_LIMITED, transfer="arib-std-b67"))])
def test_existing_hdr_is_protected_from_manual_sdr_and_standardization(hdr, signal):
    options = dict(color_analysis_enabled=True, color_analysis_action="manual", color_manual_source="pal",
        color_standardize_sdr="bt709", sdr_hdr_enabled=True)
    media = _media(signal, hdr=hdr)
    assert video_color_planning.prepare_video_color(SimpleNamespace(), None, media, "h265", options) is media
    assert "_source_color_filter" not in options
    assert not decide_sdr_hdr_enhancement(media, target_codec="h265", encoder_options=options).applied
    if hdr == "hlg":
        assert hdr10_output_args(media, "h265") == []
        assert "arib-std-b67" in hlg_output_args(media, "h265")


def test_evidence_keeps_container_and_stream_conflicts_and_hdr_light_values():
    evidence = collect_color_evidence({"colour_range": "Limited", "matrix_coefficients_Original": "BT.470BG"},
        {"color_space": "bt709", "side_data_list": [{"side_data_type": "Mastering display metadata", "min_luminance": "1/1000"},
            {"side_data_type": "Content light level metadata", "max_content": 742, "max_average": 303}]},
        pix_fmt="yuv420p10le", bit_depth=10, hdr_format=None, dolby_vision=False, hdr10plus=False)
    assert evidence.state == "widersprüchlich" and evidence.conflicts == ("matrix",)
    assert evidence.agreed.range == "tv" and evidence.chroma == "4:2:0"
    assert evidence.mastering_display and (evidence.max_cll, evidence.max_fall) == (742, 303)


def test_missing_upscaled_dvd_does_not_become_bt709_by_resolution(monkeypatch):
    media = _media(ColorSignal(range="tv"))
    log = SimpleNamespace(log=lambda *_: None)
    monkeypatch.setattr(video_color_planning, "analyze_color_samples", lambda *_args, **_kwargs: ColorSampleReport(30, 20))
    options = dict(color_analysis_enabled=True, color_analysis_action="confident", sdr_hdr_enabled=True)
    effective = video_color_planning.prepare_video_color(log, None, media, "h265", options)
    assert effective is media and "_sdr_color_output" not in options
    assert _media(EMPTY).primary_video.color_evidence.state == "fehlend"
    assert media.primary_video.color_evidence.state == "teilweise definiert"
    assert len(_candidate_signals(media.primary_video.color_evidence, None)) >= 5


def test_untagged_reference_can_rank_but_cannot_apply_a_guess():
    pal = COLOR_PRESETS["pal"][1]
    scores = (ColorCandidateScore("PAL", pal, .90, "", .02, 10), ColorCandidateScore("709", BT709_LIMITED, .60, "", .06, 10))
    evidence = _media(EMPTY).primary_video.color_evidence
    assert _rank(scores, evidence, False)[1] is None
    assert _rank(scores, evidence, True)[1] == pal


def test_separate_tagging_standardization_and_comfy_normalization():
    log = SimpleNamespace(log=lambda *_: None)
    source = _media(EMPTY)
    common = dict(color_analysis_enabled=True, color_analysis_action="manual", color_manual_source="pal")
    tag = common.copy()
    video_color_planning.prepare_video_color(log, None, source, "h265", tag)
    assert tag["_source_color_filter"].startswith("setparams=")
    assert tag["_sdr_color_output"] == COLOR_PRESETS["pal"][1]
    convert = {**common, "color_standardize_sdr": "bt709"}
    effective = video_color_planning.prepare_video_color(log, None, source, "h265", convert)
    assert convert["_source_color_filter"].startswith("zscale=")
    assert effective.primary_video.color_primaries == "bt709"
    native = {**common, "sdr_hdr_enabled": True, "sdr_hdr_backend": "ffmpeg", "_sdr_hdr_libplacebo_available": True}
    effective = video_color_planning.prepare_video_color(log, None, source, "h265", native)
    assert native["_source_color_filter"].startswith("setparams=")
    assert decide_sdr_hdr_enhancement(effective, target_codec="h265", encoder_options=native).applied
    assert _comfyui_display_aspect(source, None) == ["-aspect", "16:9"]


def test_output_contract_verifies_all_four_color_fields():
    expected = ExpectedMediaContract("mkv", "h265", 1, (), (), expected_color=HDR10_LIMITED)
    stream = dict(codec_name="hevc", color_primaries="bt2020", color_transfer="smpte2084", color_space="bt2020nc", color_range="tv")
    assert not evaluate_video_contract(expected, [stream]).errors
    assert evaluate_video_contract(expected, [{**stream, "color_range": "pc"}]).errors


@pytest.mark.parametrize("mode", ["tags", "pixels"])
def test_real_ffmpeg_yuv_values_and_output_tags(mode, tmp_path: Path):
    import shutil

    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg-Werkzeuge fehlen")
    if " zscale " not in subprocess.check_output([ffmpeg, "-hide_banner", "-filters"], text=True, errors="replace"):
        pytest.skip("FFmpeg ohne zscale")
    pal = COLOR_PRESETS["pal"][1]
    raw = bytes([81]) * 64 * 64 + bytes([90]) * 32 * 32 + bytes([240]) * 32 * 32
    src = [ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "64x64", "-i", "pipe:0"]
    output = str(tmp_path / "sample.mkv")
    effect, target = (set_color_params(pal), pal) if mode == "tags" else (zscale_sdr(pal, BT709_LIMITED), BT709_LIMITED)
    subprocess.run(src + ["-vf", effect, "-c:v", "ffv1", *color_output_args(target), output], input=raw, check=True)
    out = subprocess.check_output([ffmpeg, "-v", "error", "-i", output, "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"])
    probe = json.loads(subprocess.check_output([ffprobe, "-v", "error", "-show_streams", "-of", "json", output]))["streams"][0]
    assert ColorSignal.from_values(probe["color_primaries"], probe["color_transfer"], probe["color_space"], probe["color_range"]) == target
    if mode == "tags":
        assert out == raw
    else:
        assert abs(out[32 * 64 + 32] - raw[32 * 64 + 32]) >= 8
