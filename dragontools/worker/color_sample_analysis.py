"""Bounded frame sampling and optional matching to a tagged original."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Lock

from ..core.media_analyzer import analyze_source_media
from ..core.video_color import COLOR_PRESETS, HDR10_LIMITED, ColorSignal, primary_color_evidence
from .color_sample_scoring import ColorCandidateScore, meaningful_frame, reference_images, score_candidate
from .frame_count_evidence import StreamIdentity
from .tool_runner import run_tool_bytes


_WIDTH, _HEIGHT = 160, 90
_CACHE: OrderedDict[tuple, ColorSampleReport] = OrderedDict()
_LOCK = Lock()


@dataclass(frozen=True, slots=True)
class ColorSampleReport:
    requested: int
    valid: int = 0
    candidates: tuple[ColorCandidateScore, ...] = ()
    confidence: str = "nicht bestimmbar"
    verified_inference: ColorSignal | None = None
    reference_note: str = ""


def _read_frames(np, path, video_index, seconds, tools, worker):
    # Treat codes as full on both sides of the resize. The candidate range
    # is applied later so one read can evaluate limited and full interpretations.
    command = [tools.ffmpeg, "-v", "error", "-nostdin", "-ss", f"{seconds:.4f}", "-i", str(path),
               "-map", f"0:{video_index}", "-an", "-sn", "-threads:v", "1",
               "-vf", f"scale={_WIDTH}:{_HEIGHT}:flags=area:in_range=full:out_range=full,format=yuv444p16le",
               "-frames:v", "2", "-f", "rawvideo", "pipe:1"]
    result = run_tool_bytes(command, label="Farbraum-Stichprobe", timeout_s=14, worker=worker, abort_on_request=True)
    size = 6 * _WIDTH * _HEIGHT
    if result.aborted or result.returncode or len(result.stdout) < size or len(result.stdout) % size:
        return ()
    return tuple(np.frombuffer(result.stdout, dtype="<u2").reshape(-1, 3, _HEIGHT, _WIDTH).astype(np.float32) / 65535)


def _find_original(path: Path) -> Path | None:
    for ending in (" - Original", " Original", ".original"):
        for suffix in dict.fromkeys((path.suffix, ".mkv", ".mp4", ".vob")):
            candidate = path.with_name(path.stem + ending + suffix)
            if candidate.is_file():
                return candidate
    return None


def _reference_media(original, media, tools, worker):
    if original is None:
        return None, None, False, "Keine Originaldatei mit dem Namenszusatz Original gefunden."
    try:
        info = analyze_source_media(str(original), tools, is_cancelled=lambda: bool(getattr(worker, "abort_requested", False)))
    except (OSError, RuntimeError, ValueError):
        return None, None, False, f"{original.name} konnte nicht ausgewertet werden."
    evidence = primary_color_evidence(info)
    if not .97 <= info.duration_s / max(media.duration_s, .01) <= 1.03:
        return None, None, False, f"{original.name} enthält eine abweichende Fassung oder Laufzeit."
    if not evidence or evidence.conflicts or evidence.hdr_evidence:
        return None, None, False, f"{original.name} besitzt keine nutzbare SDR-Referenz-Colorimetry."
    if evidence.agreed.complete:
        return info, evidence.agreed, True, f"Referenz: {original.name} ({evidence.agreed.label()})."
    video = info.primary_video
    if video.codec in {"mpeg2video", "MPEG Video"} and video.width == 720 and video.height in {480, 576}:
        preset = COLOR_PRESETS["pal" if video.height == 576 else "ntsc"][1]
        if evidence.agreed.describes(preset):
            return info, preset, False, f"Vergleich mit {original.name} unter DVD-Annahme {preset.label()}."
    return None, None, False, f"{original.name} besitzt keine eindeutige SDR-Referenz-Colorimetry."


def _candidate_signals(evidence, reference):
    known = evidence.agreed
    if known.complete and not evidence.conflicts and reference is None:
        return (("Farbsignal laut Quelle", known),)
    candidates = list(COLOR_PRESETS.values())
    if reference and reference.complete:
        candidates.insert(0, ("Farbsignal der Originaldatei", reference))
    compare_tagged = known.complete and reference is not None
    if compare_tagged:
        candidates.insert(0, ("Farbsignal laut Quelle", known))
    if evidence.hdr_evidence or (known.primaries == "bt2020" and evidence.bit_depth and evidence.bit_depth >= 10):
        candidates.extend((("BT.2020 PQ", HDR10_LIMITED), ("BT.2020 HLG", replace(HDR10_LIMITED, transfer="arib-std-b67"))))
    unique = {}
    for label, base in candidates:
        # Preserve uncontested source fields. Conflicting fields remain open to
        # comparison, but cannot be overwritten by an automatic decision.
        candidate = base if compare_tagged else replace(base, **{
            name: value for name in ("primaries", "transfer", "matrix", "range")
            if (value := getattr(known, name)) and name not in evidence.conflicts
        })
        if candidate.matrix not in {"bt709", "bt470bg", "smpte170m", "bt2020nc", "bt2020c"}:
            continue
        if candidate.primaries not in {"bt709", "bt470bg", "smpte170m", "bt2020"}:
            continue
        if candidate.transfer in {"smpte2084", "arib-std-b67"} and candidate.primaries != "bt2020":
            continue
        candidate_label = label if candidate == base else "Kandidat mit vorhandenen Farbangaben"
        unique.setdefault(candidate, candidate_label)
        if known.range is None:
            unique.setdefault(replace(candidate, range="pc" if candidate.range == "tv" else "tv"), candidate_label)
    return tuple((label, signal) for signal, label in unique.items())


def _rank(ranked, evidence, trusted_reference):
    if not ranked:
        return "nicht bestimmbar", None
    if evidence.agreed.complete and not evidence.conflicts:
        return "durch Metadaten bestätigt", None
    with_ref = sorted((item for item in ranked if item.reference_frames >= 6), key=lambda item: item.reference_error)
    if not evidence.conflicts and trusted_reference and with_ref:
        best = with_ref[0]
        alternatives = [item for item in with_ref[1:] if item.reference_frames >= best.reference_frames - 1]
        if alternatives and best.reference_error <= .055 and alternatives[0].reference_error - best.reference_error >= .012:
            return "hohe Plausibilität aus bestätigter Originalreferenz", best.signal
    margin = ranked[0].score - ranked[1].score if len(ranked) > 1 else 0
    return ("mittlere Plausibilität" if margin >= .12 else "geringe Plausibilität"), None


def _compute(np, media, evidence, settings, original, tools, worker, *, anime):
    reference_media, reference_signal, trusted_reference, note = (
        _reference_media(original, media, tools, worker) if settings.compare_original else (None, None, False, "")
    )
    duration = media.duration_s
    if duration <= 0 or media.primary_video.index < 0:
        return ColorSampleReport(settings.samples, reference_note=note or "Keine gültige Laufzeit oder Videospur.")
    frames, reference = [], []
    for index in range(settings.samples):
        seconds = duration * (.06 + .86 * (index + .5) / settings.samples)
        for offset in (0, min(6, duration * .015), -min(6, duration * .015)):
            if getattr(worker, "abort_requested", False):
                return ColorSampleReport(settings.samples, reference_note="Abgebrochen")
            instant = max(0, seconds + offset)
            samples = _read_frames(np, media.path, media.primary_video.index, instant, tools, worker)
            if not samples or not meaningful_frame(np, samples[0], samples[-1]):
                continue
            frames.append(samples[0])
            if reference_media is not None:
                aligned = instant * reference_media.duration_s / duration
                originals = _read_frames(np, original, reference_media.primary_video.index, aligned, tools, worker)
                reference.append(originals[0] if originals and meaningful_frame(np, originals[0]) else None)
            else:
                reference.append(None)
            break
    if not frames:
        return ColorSampleReport(settings.samples, reference_note=note)
    reference = reference_images(np, reference, reference_signal) if reference_signal else reference
    ranked = tuple(sorted((score_candidate(np, label, signal, frames, reference, anime=anime)
        for label, signal in _candidate_signals(evidence, reference_signal)), key=lambda candidate: candidate.score, reverse=True))
    confidence, inferred = _rank(ranked, evidence, trusted_reference)
    return ColorSampleReport(settings.samples, len(frames), ranked, confidence, inferred, note)


def analyze_color_samples(media, evidence, settings, tools, worker, *, anime=False):
    try:
        import numpy as np
    except ImportError:
        return ColorSampleReport(settings.samples, reference_note="NumPy für die Bildstichproben fehlt.")
    original = _find_original(Path(media.path)) if settings.compare_original else None
    source_id = StreamIdentity.capture(media.path)
    original_id = StreamIdentity.capture(original) if original else None
    key = (source_id, original_id, evidence, media.duration_s, media.primary_video.index, settings, anime, str(tools.ffmpeg))
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    result = _compute(np, media, evidence, settings, original, tools, worker, anime=anime)
    if not getattr(worker, "abort_requested", False) and source_id.matches(media.path) and (original_id is None or original_id.matches(original)):
        with _LOCK:
            _CACHE[key] = result
            if len(_CACHE) > 64:
                _CACHE.popitem(last=False)
    return result
