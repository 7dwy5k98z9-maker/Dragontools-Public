# -*- coding: utf-8 -*-
from __future__ import annotations

from types import SimpleNamespace

import pytest

from dragontools.worker import converter_detection
from dragontools.worker.converter_detection import (
    ConverterDetectionHelper,
    _autocrop_probe_offsets,
    _imax_probe_offsets,
    _sanitize_imax_interval,
)


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_autocrop_preserves_picture_outside_dominant_dark_intro(monkeypatch, mode):
    # A two-hour UHD source has only 42-pixel bars. The dark intro's modal
    # rectangle would remove 926 pixels and cut visible picture later on.
    dark = "crop=3840:1234:0:294\n" * 80
    bright = "crop=3840:2076:0:42\n" * 3
    calls = []

    def run(cmd, **_kwargs):
        calls.append(int(cmd[cmd.index("-ss") + 1]))
        return SimpleNamespace(returncode=0, stdout="", stderr=dark + bright)

    monkeypatch.setattr(converter_detection.subprocess, "run", run)
    worker = SimpleNamespace(tools=SimpleNamespace(ffmpeg="ffmpeg"),
                             log=lambda *_: None, _logger=SimpleNamespace(info=lambda *_: None))
    crop = ConverterDetectionHelper(worker).detect_crop("source.mkv", 3840, 2160, mode=mode, duration_s=1300)
    assert crop == "crop=3840:2076:0:42"
    assert calls == ([30] if mode == "single" else [30, 630, 1230])


@pytest.mark.parametrize("raw,expected", [
    ("crop=1600:800:0:100\ncrop=1600:800:320:180", (1920, 880, 0, 100)),
    ("crop=1920:804:0:138\ncrop=1920:1080:0:0", (1920, 1080, 0, 0)),
    ("crop=2000:900:0:0\ncrop=1920:804:0:138\ncrop=0:0:0:0", (1920, 804, 0, 138)),
    ("crop=1920:900:0:200", None),
    ("no usable picture", None),
])
def test_autocrop_envelope_keeps_all_valid_picture_edges(raw, expected):
    result = converter_detection._crop_envelope_from_output(raw, source_w=1920, source_h=1080)
    assert result == (converter_detection.CropRect(*expected) if expected else None)


def test_autocrop_full_picture_in_one_probe_protects_multi_point_job(monkeypatch):
    def run(cmd, **_kwargs):
        offset = int(cmd[cmd.index("-ss") + 1])
        return SimpleNamespace(returncode=0, stdout="", stderr=(
            "crop=1920:1080:0:0" if offset == 630 else "crop=1920:804:0:138\n" * 20
        ))
    monkeypatch.setattr(converter_detection.subprocess, "run", run)
    worker = SimpleNamespace(tools=SimpleNamespace(ffmpeg="ffmpeg"),
                             log=lambda *_: None, _logger=SimpleNamespace(info=lambda *_: None))
    assert ConverterDetectionHelper(worker).detect_crop(
        "source.mkv", 1920, 1080, mode="multi", duration_s=1300,
    ) is None


def test_imax_probe_offsets_nutzen_einstellbares_intervall():
    assert _sanitize_imax_interval(5) == 30
    assert _sanitize_imax_interval(90) == 90
    assert _sanitize_imax_interval(999) == 600
    assert _imax_probe_offsets(400, 90) == [60, 150, 240, 330]
    assert _autocrop_probe_offsets(1500, start_s=30, interval_s=600) == [30, 630, 1230]


def test_imax_auto_erkennt_wechselnde_aktive_bildflaeche(monkeypatch):
    calls: list[int] = []

    def fake_run(cmd, **_kwargs):
        offset = int(cmd[cmd.index("-ss") + 1])
        calls.append(offset)
        if offset < 200:
            crop = "crop=1920:1080:0:0"
        else:
            crop = "crop=1920:804:0:138"
        return SimpleNamespace(stdout="", stderr=f"[Parsed_cropdetect_0] {crop}\n")

    monkeypatch.setattr(converter_detection.subprocess, "run", fake_run)

    worker = SimpleNamespace(
        tools=SimpleNamespace(ffmpeg="ffmpeg"),
        log=lambda *_args: None,
    )
    helper = ConverterDetectionHelper(worker)

    detected = helper.detect_imax_auto(
        "film.mkv",
        duration_s=400,
        source_w=1920,
        source_h=1080,
        interval_s=90,
    )

    assert detected is True
    assert calls == [60, 150, 240, 330]


def test_imax_auto_respektiert_mindestanzahl_verwertbarer_punkte(monkeypatch):
    def fake_run(cmd, **_kwargs):
        offset = int(cmd[cmd.index("-ss") + 1])
        crop = "crop=1920:1080:0:0" if offset < 200 else "crop=1920:804:0:138"
        return SimpleNamespace(stdout="", stderr=f"[Parsed_cropdetect_0] {crop}\n")

    monkeypatch.setattr(converter_detection.subprocess, "run", fake_run)

    worker = SimpleNamespace(
        tools=SimpleNamespace(ffmpeg="ffmpeg"),
        log=lambda *_args: None,
    )
    helper = ConverterDetectionHelper(worker)

    detected = helper.detect_imax_auto(
        "film.mkv",
        duration_s=400,
        source_w=1920,
        source_h=1080,
        interval_s=90,
        probe_duration_s=3,
        min_variance_percent=15,
        min_hits=5,
    )

    assert detected is False


def test_imax_auto_bleibt_aus_bei_konstanter_aktiver_bildflaeche(monkeypatch):
    def fake_run(cmd, **_kwargs):
        return SimpleNamespace(stdout="", stderr="[Parsed_cropdetect_0] crop=1920:804:0:138\n")

    monkeypatch.setattr(converter_detection.subprocess, "run", fake_run)

    worker = SimpleNamespace(
        tools=SimpleNamespace(ffmpeg="ffmpeg"),
        log=lambda *_args: None,
    )
    helper = ConverterDetectionHelper(worker)

    detected = helper.detect_imax_auto(
        "film.mkv",
        duration_s=400,
        source_w=1920,
        source_h=1080,
        interval_s=90,
    )

    assert detected is False
