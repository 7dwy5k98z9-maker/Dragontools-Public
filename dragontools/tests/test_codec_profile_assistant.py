from __future__ import annotations

import pytest

from dragontools.core.codec_profile_assistant import (
    assistant_profiles_for_codec,
    profile_for_assistant_key,
)


def test_h265_assistant_profiles_cover_cpu_and_nvenc():
    suggestions = assistant_profiles_for_codec("h265")
    labels = {suggestion.label for suggestion in suggestions}
    keys = {suggestion.key for suggestion in suggestions}
    encoders = {
        suggestion.profile["encoder_options"]["encoder"]
        for suggestion in suggestions
    }

    assert "Anime klein" in labels
    assert "Anime Serie klein OK CPU" in labels
    assert "Anime Serie mittel gut NVENC" in labels
    assert "4K TV mittel gut CPU" in labels
    assert "TV Film klein OK NVENC" in labels
    assert "h265_anime_series_small_cpu" in keys
    assert "h265_tv_4k_medium_nvenc" in keys
    assert "NVENC schnell" in labels
    assert {"cpu", "nvenc"}.issubset(encoders)
    assert all(suggestion.profile["codec"] == "h265" for suggestion in suggestions)
    assert len(suggestions) >= 24


def test_av1_assistant_profiles_use_numeric_svt_presets():
    suggestions = assistant_profiles_for_codec("av1")
    presets = {suggestion.profile["preset"] for suggestion in suggestions}

    assert {"5", "6", "7"}.issubset(presets)
    assert all(suggestion.profile["codec"] == "av1" for suggestion in suggestions)


def test_profile_for_assistant_key_returns_copy():
    first = profile_for_assistant_key("h265", "h265_anime_small_cpu")
    second = profile_for_assistant_key("h265", "h265_anime_small_cpu")

    assert first is not None
    assert second is not None
    first["crf"] = 99
    first["encoder_options"]["encoder"] = "amf"
    assert second["crf"] == 21
    assert second["encoder_options"]["encoder"] == "cpu"


def test_anime_series_cpu_profile_uses_animation_and_more_lookahead():
    profile = profile_for_assistant_key("h265", "h265_anime_series_small_cpu")

    assert profile is not None
    assert profile["crf"] == 21
    assert profile["encoder_options"]["tune"] == "animation"
    assert profile["encoder_options"]["bf"] == 10
    assert profile["encoder_options"]["rc_lookahead"] == 60


@pytest.mark.parametrize(("key", "arguments"), [
    ("h265_measured_fast", {"-c:v": "hevc_nvenc", "-preset": "p6", "-cq": "26", "-multipass": "qres"}),
    ("h265_measured_balanced", {"-c:v": "libx265", "-preset": "medium", "-crf": "22"}),
    ("h265_measured_small", {"-c:v": "libx265", "-preset": "medium", "-crf": "25"}),
])
def test_measured_h265_profiles_reach_the_encoder_as_selected(tmp_path, key, arguments):
    from dragontools.core.encoder_profile_override import effective_encoder_settings, profile_to_override
    from dragontools.core.profile_manager import ProfileManager
    from dragontools.worker.encoder_args import _vid_args

    profile = ProfileManager(tmp_path / "profiles.json").get(key)
    assert profile == profile_for_assistant_key("h265", key)
    settings = effective_encoder_settings(
        default_codec="h265", default_crf=18, default_preset="slow", default_scale_mode="720p",
        default_encoder_options={"encoder": "qsv", "lookahead_depth": 100},
        file_override={"encoder_profile": profile_to_override(key, profile, default_codec="h265")},
    )
    args = _vid_args(settings["codec"], settings["crf"], settings["preset"], settings["encoder_options"])
    assert settings["scale_mode"] == "original"
    assert {flag: args[args.index(flag) + 1] for flag in arguments} == arguments
