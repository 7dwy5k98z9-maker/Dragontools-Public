"""Prepare color processing for the current video without mutating cached probes."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ..core.media_metadata import normalize_video_codec
from ..core.type_utils import _safe_bool
from ..core.video_color import (
    BT709_LIMITED, COLOR_PRESETS, can_convert_sdr, primary_color_evidence,
    set_color_params, source_is_protected_hdr, zscale_sdr,
)
from ..core.video_color_settings import ColorSettings
from ..rules.move_rules import parse_series_match_details
from .color_sample_analysis import analyze_color_samples
from .log_dispatch import dispatch_log, worker_verbose_log


def _content_kind(media, options):
    selected = options.get("content_kind") or options.get("media_kind")
    if selected in {"film", "tv", "anime"}:
        return selected
    path = Path(media.path)
    if any("anime" in part.casefold() for part in path.parts):
        return "anime"
    return "tv" if parse_series_match_details(path.name) else "film"


def _write_report(verbose, media, evidence, samples):
    if not callable(verbose):
        return
    verbose(f"[Color Analysis] {Path(media.path).name} · {media.primary_video.width}×{media.primary_video.height} · {evidence.state}")
    verbose(f"[Color Analysis] Primärfarben/Transfer/Matrix/Bereich: FFprobe={evidence.ffprobe.label()}, "
            f"MediaInfo={evidence.mediainfo.label()}, Streamangaben laut MediaInfo={evidence.mediainfo_original.label()}, "
            f"MKVToolNix={evidence.matroska.label()}, Konflikte={evidence.conflicts or 'keine'}")
    verbose(f"[Color Analysis] Pixelformat={evidence.pix_fmt or '?'}, Farbtiefe={evidence.bit_depth or '?'}, "
            f"Chroma={evidence.chroma or '?'}, HDR={evidence.hdr_format or 'keine eindeutige Kennung'}, "
            f"HDR10+={evidence.hdr10plus}, DV={evidence.dolby_vision}, Mastering={dict(evidence.mastering_display) or 'fehlt'}, "
            f"MaxCLL={evidence.max_cll or 'fehlt'}, MaxFALL={evidence.max_fall or 'fehlt'}")
    if samples is not None:
        verbose(f"[Frame Analysis] {samples.valid}/{samples.requested} verwertbare Frames. {samples.confidence}. {samples.reference_note}")
        for item in samples.candidates:
            verbose(f"[Frame Analysis] {item.label} · {item.signal.label()} · Plausibilitätswert {item.score:.4f} · {item.explanation}")


def _effective_media(media, signal):
    video = replace(media.primary_video, color_primaries=signal.primaries, color_transfer=signal.transfer, color_space=signal.matrix)
    return replace(media, video_streams=[video, *media.video_streams[1:]], color_range=signal.range,
        transfer_characteristics=signal.transfer, matrix_coefficients=signal.matrix)


def prepare_video_color(worker, tools, media, codec, options):
    evidence = primary_color_evidence(media)
    if evidence is None:
        return media
    content_kind = _content_kind(media, options)
    settings = ColorSettings.from_options(options, content_kind)
    hdr = _safe_bool(options.get("sdr_hdr_enabled"), False) and normalize_video_codec(codec) in {"hevc", "av1"}
    if not settings.enabled and settings.standardize == "original" and not hdr:
        return media
    verbose = worker_verbose_log(worker)
    reporting = settings.enabled or settings.standardize != "original"
    protected = source_is_protected_hdr(media)
    samples = _sample_if_requested(media, evidence, settings, tools, worker, content_kind, protected)
    if reporting:
        _write_report(verbose, media, evidence, samples)
    if protected:
        if reporting and callable(verbose):
            verbose("[Color Conversion] Vorhandenes HDR-Signal wird von der SDR-Farbkorrektur ausgenommen.")
        return media
    resolved = _resolve_source_color(worker, evidence, settings, samples, hdr, options)
    if resolved is None:
        return media
    source, provenance = resolved
    target = _plan_sdr_color_transform(worker, source, provenance, settings.standardize, hdr, options)
    if reporting and callable(verbose):
        operation = "Pixel konvertieren" if target != source else ("Farbtags setzen" if provenance != "Metadaten" else "Farbwerte beibehalten")
        verbose(f"[Color Conversion] {operation} · Quelle {source.label()} · Ziel {target.label()} · {provenance}")
    return _effective_media(media, target)


def _sample_if_requested(media, evidence, settings, tools, worker, content_kind, protected):
    if protected or not settings.enabled or settings.action == "manual":
        return None
    if evidence.state == "definiert" and not settings.compare_original:
        return None
    return analyze_color_samples(media, evidence, settings, tools, worker, anime=content_kind == "anime")


def _resolve_source_color(worker, evidence, settings, samples, hdr, options):
    if settings.enabled and settings.action == "manual" and settings.manual in COLOR_PRESETS:
        source, provenance = replace(COLOR_PRESETS[settings.manual][1], **dict(settings.overrides)), "manuell eingestellt"
    elif evidence.conflicts:
        options["_sdr_color_conflict"] = ", ".join(evidence.conflicts)
        if settings.enabled or hdr:
            dispatch_log(worker.log, "Farbparameter widersprechen sich. Für SDR→HDR ist eine eindeutige Eingabe erforderlich.", "warn")
        return None
    elif settings.enabled and settings.action == "confident" and samples and samples.verified_inference:
        source, provenance = samples.verified_inference, "aus bestätigter Originalreferenz abgeleitet"
    else:
        source, provenance = evidence.agreed, "Metadaten"

    if not can_convert_sdr(source):
        if hdr:
            options["_sdr_color_incomplete"] = True
        if settings.enabled and evidence.state != "definiert":
            dispatch_log(worker.log, "Farbparameter sind nicht eindeutig genug für eine automatische Übernahme.", "warn")
        return None
    return source, provenance


def _plan_sdr_color_transform(worker, source, provenance, standardize_mode, hdr, options):
    backend = str(options.get("sdr_hdr_backend") or "ffmpeg")
    standardize = standardize_mode == "bt709" or (standardize_mode == "auto" and source.matrix in {"bt470bg", "smpte170m"})
    comfy = hdr and backend == "comfyui"
    write_tags = provenance != "Metadaten"
    target = BT709_LIMITED if standardize or comfy else source
    if target != source:
        options["_source_color_filter"] = zscale_sdr(source, target)
        if comfy and not standardize:
            options["_comfyui_only_color_conversion"] = (source, write_tags)
    elif write_tags or (hdr and backend in {"comfyui", "ffmpeg"}):
        options["_source_color_filter"] = set_color_params(source)

    if hdr and backend == "ffmpeg":
        options["_sdr_hdr_native_color"] = True
    if target != source or write_tags:
        options["_sdr_color_output"] = target
        dispatch_log(worker.log, f"Farbsignal {source.label()} ({provenance}) → {target.label()}.", "info")
    return target


def restore_color_if_comfyui_unavailable(media, effective_media, options):
    fallback = options.pop("_comfyui_only_color_conversion", None)
    if not fallback or options.get("_comfyui_backend_ready"):
        return effective_media
    source, write_tags = fallback
    options.pop("_sdr_color_output", None)
    options.pop("_source_color_filter", None)
    if write_tags:
        options["_sdr_color_output"] = source
        options["_source_color_filter"] = set_color_params(source)
        return _effective_media(media, source)
    return media
