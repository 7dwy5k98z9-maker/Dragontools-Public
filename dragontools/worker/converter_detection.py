# -*- coding: utf-8 -*-
"""
dragontools/worker/converter_detection.py

Ausgelagerte Erkennungs-Funktionen des ConverterThread:
    - detect_crop         : Auto-Crop via ffmpeg cropdetect
    - detect_imax_auto    : IMAX-Erkennung über wechselnde Aspect-Ratios
"""
from __future__ import annotations

import re
import subprocess
import traceback
from pathlib import Path


from ..core.process_runner import subprocess_no_window_kwargs as _no_window_kwargs
from ..core.autocrop_sampling import statistical_autocrop_plan
from .crop_geometry import CropRect, normalize_crop_rect


def _tools(worker):
    services = getattr(worker, "_services", None)
    tools = getattr(services, "tools", None) if services is not None else None
    return tools if tools is not None else getattr(worker, "tools")


def _safe_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _sanitize_imax_interval(value) -> int:
    return max(30, min(600, _safe_int(value, 90)))


def _sanitize_autocrop_mode(value) -> str:
    value = str(value or "").strip().lower()
    return value if value in {"multi", "statistical"} else "single"


def _sanitize_autocrop_start(value) -> int:
    return max(0, min(3600, _safe_int(value, 30)))


def _sanitize_autocrop_duration(value) -> int:
    return max(2, min(120, _safe_int(value, 45)))


def _sanitize_autocrop_interval(value) -> int:
    return max(60, min(1800, _safe_int(value, 600)))


def _imax_probe_offsets(duration_s: float, interval_s: int) -> list[int]:
    if duration_s < 60:
        return []
    interval_s = _sanitize_imax_interval(interval_s)
    end = max(0, int(duration_s) - 10)
    if end <= 60:
        return []
    return list(range(60, end, interval_s))


def _autocrop_probe_offsets(duration_s: float | None, *, start_s: int, interval_s: int) -> list[int]:
    start_s = _sanitize_autocrop_start(start_s)
    interval_s = _sanitize_autocrop_interval(interval_s)
    if not duration_s or duration_s <= start_s + 10:
        return [start_s]
    end = max(start_s, int(duration_s) - 10)
    offsets = list(range(start_s, end, interval_s))
    return offsets or [start_s]


def _best_crop_from_output(
    raw: str,
    *,
    source_w: int = 0,
    source_h: int = 0,
) -> tuple[int, int, int, int] | None:
    matches = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", raw or "")
    if not matches:
        if source_w > 0 and source_h > 0:
            return source_w, source_h, 0, 0
        return None

    counts: dict[tuple[int, int, int, int], int] = {}
    for match in matches:
        crop = tuple(int(part) for part in match)
        counts[crop] = counts.get(crop, 0) + 1
    return max(counts, key=lambda crop: (counts[crop], crop[0] * crop[1]))


def _crop_envelope_from_output(raw: str, *, source_w: int, source_h: int) -> CropRect | None:
    """Only remove borders outside every valid detected picture rectangle.

    Dark scenes and titles can dominate the frequency count while covering
    much less than the actual picture. Include all probe points and frames,
    so a brighter scene or a changing aspect ratio protects visible content.
    """
    rectangles = [
        CropRect(*(int(part) for part in match))
        for match in re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", raw or "")
    ]
    valid = [rect for rect in rectangles if (
        rect.width > 0 and rect.height > 0
        and rect.x + rect.width <= source_w and rect.y + rect.height <= source_h
    )]
    return _crop_envelope(valid)


def _crop_envelope(rectangles):
    if not rectangles:
        return None
    left = min(rect.x for rect in rectangles)
    top = min(rect.y for rect in rectangles)
    right = max(rect.x + rect.width for rect in rectangles)
    bottom = max(rect.y + rect.height for rect in rectangles)
    return CropRect(right - left, bottom - top, left, top)


class ConverterDetectionHelper:
    """Bündelt die Erkennungs-Funktionen (Crop, IMAX)."""

    def __init__(self, worker, *, probe_runner=None, on_crop_sample=None):
        self.worker = worker
        self._probe_runner = probe_runner or self._default_probe_runner
        self._on_crop_sample = on_crop_sample

    @staticmethod
    def _default_probe_runner(cmd, timeout):
        return subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs(), timeout=timeout,
        )

    # ------------------------------------------------------------------
    def detect_crop(
        self,
        path: str,
        w: int,
        h: int,
        mode: str = "single",
        start_s: int = 30,
        probe_duration_s: int = 45,
        interval_s: int = 600,
        duration_s: float | None = None,
        *, statistical_options: dict | None = None, on_disagreement=None,
    ) -> str | None:
        """
        Cropdetect via ffmpeg. Alignment: mod 2 (Codec-Pflicht).
        NVENC-Alignment auf 32 ist nicht nötig - das conformance-window-Problem
        wird für DV über Level 5 RPU geloest, für Standard-MKV existiert es nicht.
        """
        worker = self.worker
        if not w or not h:
            worker.log("Auto-Crop übersprungen: Auflösung der Quelle ist unbekannt.", "warn")
            return None
        mode = _sanitize_autocrop_mode(mode)
        start_s = _sanitize_autocrop_start(start_s)
        probe_duration_s = _sanitize_autocrop_duration(probe_duration_s)
        interval_s = _sanitize_autocrop_interval(interval_s)
        offsets = [start_s]
        if mode == "multi":
            offsets = _autocrop_probe_offsets(
                duration_s,
                start_s=start_s,
                interval_s=interval_s,
            )
        elif mode == "statistical":
            plan = statistical_autocrop_plan(duration_s, probe_duration_s, statistical_options)
            if plan is None:
                worker.log("Auto-Crop übersprungen: Laufzeit oder statistischer Analysebereich ist ungültig.", "warn")
                return None
            offsets, probe_duration_s = plan.offsets, plan.probe_duration_s
            worker._logger.info(
                f"Statistische Mehrpunktanalyse: {len(offsets)} Messpunkt(e), "
                f"Bereich {plan.region_start_s:.1f}–{plan.region_end_s:.1f} s, "
                f"je {probe_duration_s:.1f} s; Startzeiten: "
                + ", ".join(f"{offset:.1f} s" for offset in offsets)
            )
        samples = self._measure_crop_samples(path, w, h, offsets, probe_duration_s, mode)
        if samples is None:
            return None
        raw_crop = _crop_envelope([rectangle for _, rectangle in samples])
        if on_disagreement is not None:
            credible = [(offset, rect) for offset, rect in samples if rect.width >= w * 0.5 and rect.height >= h * 0.5]
            if len({rectangle for _, rectangle in credible}) > 1:
                raw_crop = on_disagreement(credible, w, h)
        if raw_crop is None:
            worker.log("Auto-Crop ohne verwertbare Messergebnisse.", "warn")
            return None
        try:
            normalized_crop = normalize_crop_rect(
                raw_crop,
                source_width=w,
                source_height=h,
            )
        except ValueError as exc:
            worker.log(f"⚠️ Auto-Crop-Geometrie ungueltig: {exc}", "warn")
            return None
        if normalized_crop != raw_crop:
            worker._logger.info(
                "Auto-Crop normalisiert: "
                f"{raw_crop.as_filter()} → {normalized_crop.as_filter()} "
                "(4:2:0, ungerade Kanten werden bevorzugt erweitert)."
            )
        cw, ch, cx, cy = (
            normalized_crop.width,
            normalized_crop.height,
            normalized_crop.x,
            normalized_crop.y,
        )
        if cw < w * 0.5 or ch < h * 0.5:
            worker.log("Auto-Crop verworfen: Die gemessene Bildfläche ist zu klein.", "warn")
            return None
        if (w - cw) < 4 and (h - ch) < 4:
            worker._logger.info("Auto-Crop: Die Messpunkte zeigen keinen durchgängigen Beschnitt ab 4 Pixeln.")
            return None
        if cx + cw > w or cy + ch > h:
            return None
        crop = f"crop={cw}:{ch}:{cx}:{cy}"
        mode_note = {"multi": "Mehrpunkt", "statistical": "Statistische Mehrpunktanalyse"}.get(mode, "Einzelpunkt")
        worker._logger.info(
            f"Auto-Crop: {crop} ({mode_note}, Quelle: {w}x{h}, beschnitten: {w-cw}×{h-ch}px)"
        )
        return crop

    # ------------------------------------------------------------------
    def _measure_crop_samples(self, path, w, h, offsets, probe_duration_s, mode):
        worker = self.worker
        samples = []
        try:
            for offset in offsets:
                cmd = [
                    _tools(worker).ffmpeg, "-hide_banner", "-ss", str(offset), "-i", path,
                    "-t", str(probe_duration_s), "-vf", "cropdetect=limit=0.08:round=2:reset=1",
                    "-an", "-sn", "-f", "null", "-",
                ]
                r = self._probe_runner(cmd, max(20, probe_duration_s + 45))
                if getattr(r, "returncode", 0) != 0:
                    worker.log(
                        f"⚠️ Auto-Crop-Probe bei Offset {offset}s fehlgeschlagen "
                        f"(rc={getattr(r, 'returncode', '?')}); Ergebnis wird ignoriert.",
                        "warn",
                    )
                    if mode == "statistical":
                        worker.log("Statistische Auto-Crop-Analyse unvollständig; Bild bleibt unbeschnitten.", "warn")
                        return None
                    continue
                part = (r.stderr or "") + (r.stdout or "")
                rectangle = _crop_envelope_from_output(part, source_w=w, source_h=h)
                if self._on_crop_sample is not None:
                    self._on_crop_sample(offset, rectangle)
                if rectangle is not None:
                    samples.append((offset, rectangle))
                    worker._logger.info(f"Auto-Crop-Messpunkt bei {offset:.1f} s: {rectangle.as_filter()}")
                elif mode == "statistical":
                    worker.log(f"Statistische Auto-Crop-Probe bei {offset:.1f} s ohne verwertbare Bildfläche; kein Beschnitt.", "warn")
                    return None
        except Exception as e:
            worker.log(
                f"⚠️ Auto-Crop-Erkennung fehlgeschlagen bei {Path(path).name}: {e}",
                "warn",
            )
            worker.log(traceback.format_exc(), "error")
            return None
        return samples

    def detect_imax_auto(
        self,
        path: str,
        duration_s: float,
        source_w: int = 0,
        source_h: int = 0,
        interval_s: int = 90,
        probe_duration_s: int = 3,
        min_variance_percent: int = 15,
        min_hits: int = 2,
    ) -> bool:
        """Analysiert die aktive Bildfläche im Film auf wechselndes Format."""
        worker = self.worker
        interval_s = _sanitize_imax_interval(interval_s)
        probe_duration_s = max(1, min(30, _safe_int(probe_duration_s, 3)))
        min_variance_percent = max(1, min(100, _safe_int(min_variance_percent, 15)))
        min_hits = max(2, min(50, _safe_int(min_hits, 2)))
        offsets = _imax_probe_offsets(duration_s, interval_s)
        if not offsets:
            return False

        ratios = []
        for offset in offsets:
            try:
                cmd = [
                    _tools(worker).ffmpeg, "-hide_banner", "-ss", str(offset), "-i", path,
                    "-t", str(probe_duration_s), "-vf", "cropdetect=limit=0.08:round=2:reset=1",
                    "-an", "-sn", "-f", "null", "-",
                ]
                r = self._probe_runner(cmd, max(20, probe_duration_s + 20))
                if getattr(r, "returncode", 0) != 0:
                    worker.log(
                        f"⚠️ IMAX-Auto-Probe bei Offset {offset}s fehlgeschlagen "
                        f"(rc={getattr(r, 'returncode', '?')}); Ergebnis wird ignoriert.",
                        "warn",
                    )
                    continue
                raw = (r.stderr or "") + (r.stdout or "")
                crop = _best_crop_from_output(raw, source_w=source_w, source_h=source_h)
                if not crop:
                    continue
                cw, ch, _cx, _cy = crop
                if cw <= 0 or ch <= 0:
                    continue
                if source_w and source_h and (cw < source_w * 0.5 or ch < source_h * 0.5):
                    continue
                ratios.append(round(cw / ch, 3))
            except Exception as e:
                worker.log(
                    f"⚠️ IMAX-Auto-Probe bei Offset {offset}s fehlgeschlagen: {e}",
                    "warn",
                )
                worker.log(traceback.format_exc(), "error")
                continue
        if len(ratios) < min_hits:
            return False
        r_min, r_max = min(ratios), max(ratios)
        variance = (r_max - r_min) / r_min if r_min > 0 else 0
        detected = variance > (min_variance_percent / 100.0)
        if detected:
            worker.log(
                f"🎬 IMAX-Auto: wechselndes aktives AR {r_min:.2f}-{r_max:.2f} "
                f"bei {len(ratios)} Prüfpunkten alle {interval_s}s "
                f"(Schwelle {min_variance_percent}%) → IMAX aktiviert",
                "info",
            )
        return detected
