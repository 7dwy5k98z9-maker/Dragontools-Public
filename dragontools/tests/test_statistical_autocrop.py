"""Sampling geometry, GUI persistence, profile handoff and crop safety."""
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QSettings

from dragontools.core import settings_conversion as cfg
from dragontools.core.autocrop_sampling import statistical_autocrop_options, statistical_autocrop_plan
from dragontools.worker import converter_detection
from dragontools.worker.encode_geometry_plan import detect_encode_crop


def _options(**kwargs):
    return {"autocrop_stat_offsets": "manual", "autocrop_stat_skip_start_s": 0,
            "autocrop_stat_skip_end_s": 0, **kwargs}


def test_three_windows_cover_beginning_middle_and_end_without_passing_eof():
    plan = statistical_autocrop_plan(1200, 45, _options(autocrop_stat_points=3))
    assert plan.offsets == (0, 577.5, 1155)
    assert plan.offsets[-1] + plan.probe_duration_s == 1200


@pytest.mark.parametrize("minutes,start,end", [(10, 30, 60), (19.9, 30, 60), (20, 60, 180),
    (40, 120, 300), (70, 300, 600), (115, 480, 900), (180, 480, 900)])
def test_automatic_duration_tiers_exclude_intros_and_credits(minutes, start, end):
    plan = statistical_autocrop_plan(minutes * 60)
    assert len(plan.offsets) == 5
    assert plan.region_start_s == start
    assert plan.region_end_s == minutes * 60 - end
    assert plan.offsets[0] == start
    assert plan.offsets[-1] + plan.probe_duration_s == pytest.approx(minutes * 60 - end)
    assert len(set(round(b - a, 6) for a, b in zip(plan.offsets, plan.offsets[1:]))) == 1


def test_automatic_short_video_uses_one_centered_window():
    plan = statistical_autocrop_plan(540, 30)
    assert plan.offsets == (255,)


@pytest.mark.parametrize("mode,start,end", [("film", 300, 900), ("series", 120, 300)])
def test_content_presets_and_custom_margins(mode, start, end):
    plan = statistical_autocrop_plan(7200, 30, {"autocrop_stat_offsets": mode})
    assert plan.region_start_s == start and plan.region_end_s == 7200 - end


def test_middle_percentage_applies_after_custom_intro_and_outro_exclusions():
    plan = statistical_autocrop_plan(1200, 30, _options(autocrop_stat_points=2,
        autocrop_stat_skip_start_s=60, autocrop_stat_skip_end_s=180,
        autocrop_stat_region="central", autocrop_stat_central_percent=50))
    assert (plan.region_start_s, plan.region_end_s) == (300, 780)
    assert plan.offsets == (300, 750)


@pytest.mark.parametrize("duration", [None, "invalid", 0, -1, float("nan"), float("inf")])
def test_unknown_or_invalid_duration_does_not_guess_crop_points(duration):
    assert statistical_autocrop_plan(duration) is None


def test_impossible_margins_skip_crop_instead_of_sampling_excluded_sections():
    assert statistical_autocrop_plan(120, options={"autocrop_stat_offsets": "film"}) is None


def test_tiny_region_has_one_short_window_without_duplicate_points():
    plan = statistical_autocrop_plan(12, options=_options(autocrop_stat_points=50))
    assert plan.offsets == (0,) and plan.probe_duration_s == 12


def test_statistical_worker_receives_duration_and_all_policy_options():
    captured = []
    options = dict(autocrop_mode="statistical", **_options(autocrop_stat_points=3))
    detect_encode_crop("source", "standard", options, imax=False, src_width=1920, src_height=1080,
        detected_duration_s=None, probe_duration_ms=lambda _: 1200000,
        detect_crop=lambda *a, **kw: captured.append((a, kw)), log=lambda *_: None,
        logger=SimpleNamespace(info=lambda *_: None))
    args, kwargs = captured[0]
    assert args[-1] == 1200 and kwargs["statistical_options"] == options


@pytest.mark.parametrize("failure", ["tool", "no_frames", None])
def test_statistical_detection_preserves_content_and_rejects_incomplete_probes(monkeypatch, failure):
    calls = []
    def run(cmd, **_kwargs):
        offset = float(cmd[cmd.index("-ss") + 1])
        calls.append(offset)
        if offset > 0 and failure:
            return SimpleNamespace(returncode=1 if failure == "tool" else 0, stdout="", stderr="")
        crop = "crop=1920:1080:0:0" if offset > 0 else "crop=1920:804:0:138\n" * 50
        return SimpleNamespace(returncode=0, stdout="", stderr=crop)
    monkeypatch.setattr(converter_detection.subprocess, "run", run)
    logs = []
    worker = SimpleNamespace(tools=SimpleNamespace(ffmpeg="ffmpeg"),
        log=lambda *a: logs.append(a), _logger=SimpleNamespace(info=lambda *_: None))
    result = converter_detection.ConverterDetectionHelper(worker).detect_crop("source", 1920, 1080,
        mode="statistical", duration_s=1200, statistical_options=_options(autocrop_stat_points=2))
    assert result is None  # Full picture, or incomplete analysis: both prohibit cropping.
    assert calls == [0, 1155]
    assert bool(logs) == bool(failure)


def test_statistical_controls_persist_and_follow_mode(qtbot, tmp_path, monkeypatch):
    from dragontools.gui import settings_dialog as module
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(module, "QSettings", lambda *_: settings)
    dialog = module.SettingsDialog(visible_sections=("autocrop",))
    qtbot.addWidget(dialog)
    dialog.autocrop_mode_combo.setCurrentIndex(dialog.autocrop_mode_combo.findData("statistical"))
    assert not dialog.autocrop_start_spin.isEnabled() and not dialog.autocrop_interval_spin.isEnabled()
    dialog.autocrop_stat_points.setValue(7)
    dialog.autocrop_disagreement_combo.setCurrentIndex(dialog.autocrop_disagreement_combo.findData("manual"))
    dialog.autocrop_stat_offsets.setCurrentIndex(dialog.autocrop_stat_offsets.findData("manual"))
    assert dialog.autocrop_stat_skip_start_s.isEnabled()
    dialog.autocrop_stat_skip_start_s.setValue(0.5)
    dialog.autocrop_stat_skip_end_s.setValue(1.25)
    dialog.autocrop_stat_region.setCurrentIndex(dialog.autocrop_stat_region.findData("central"))
    dialog.autocrop_stat_central_percent.setValue(25)
    assert dialog._video_section.save()
    settings.sync()
    values = statistical_autocrop_options(settings)
    assert values["autocrop_stat_skip_start_s"] == 30
    assert values["autocrop_stat_skip_end_s"] == 75
    restored = module.SettingsDialog(visible_sections=("autocrop",))
    qtbot.addWidget(restored)
    assert restored.autocrop_mode_combo.currentData() == "statistical"
    assert restored.autocrop_stat_points.value() == 7
    assert restored.autocrop_disagreement_combo.currentData() == "manual"
    assert restored.autocrop_stat_central_percent.value() == 25
    assert restored.autocrop_stat_skip_end_s.value() == 1.25
    assert restored.autocrop_stat_central_percent.isEnabled()
    restored.autocrop_mode_combo.setCurrentIndex(1)
    assert restored.autocrop_interval_spin.isEnabled() and restored.autocrop_start_spin.isEnabled()
    assert restored.autocrop_stat_group.isHidden()


def test_profile_overlay_keeps_statistical_policy(qtbot):
    from dragontools.gui.encoder_profile_options import ProfilePolicySettings
    base = SimpleNamespace(value=lambda key, default=None, **kw: default)
    options = _options(autocrop_stat_points=4, autocrop_stat_region="central", autocrop_stat_central_percent=60)
    overlay = ProfilePolicySettings(base, options)
    assert statistical_autocrop_options(overlay) == {**statistical_autocrop_options(base), **options}


def test_encoder_option_collection_keeps_statistical_profile_values():
    from dragontools.gui.encoder_settings_options import EncoderSettingsOptionsMixin
    class Controller(EncoderSettingsOptionsMixin):
        _default_codec = "h265"
        def _active_encoder(self):
            return "auto"
    options = dict(autocrop_mode="statistical", **_options(autocrop_stat_points=9,
        autocrop_stat_region="central", autocrop_stat_central_percent=40))
    controller = Controller()
    check = SimpleNamespace(isChecked=lambda: True)
    controller._ui = SimpleNamespace(widgets=SimpleNamespace(preserve_dv_cb=check,
        preserve_hdrplus_cb=check, autocrop_cb=check, imax_detect_cb=check))
    controller._settings = SimpleNamespace(value=lambda key, default=None, **kw: default)
    controller._state = SimpleNamespace(profile_options=options)
    collected = controller.collect_enc_opts()
    assert all(collected[key] == value for key, value in options.items())
