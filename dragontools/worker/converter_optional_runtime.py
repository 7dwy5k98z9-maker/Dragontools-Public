# -*- coding: utf-8 -*-
"""Optionale Runtime-Capabilities des Standard-Converters.

Dieses Modul hält die Erkennung optionaler Backends bewusst aus dem zentralen
``ConverterRuntimeBuilder`` heraus. Fehlende Werkzeuge oder lokale Dienste dürfen
den bestehenden FFmpeg-/DV-/HDR10+-Betrieb niemals blockieren.
"""
from __future__ import annotations

from .hdr10plus_generator_client import HDR10PlusGeneratorClient, generator_executable_available
from .sdr_hdr_runtime import ffmpeg_has_libplacebo
from .comfyui_runtime import configure_comfyui_runtime
from .video_color_planning import prepare_video_color, restore_color_if_comfyui_unavailable
from .log_dispatch import dispatch_log
from ..core.file_override_normalization import normalize_override_dict
from ..core.encoder_profile_override import file_override_may_enable_encoder_option
from ..core.sdr_hdr_enhancement import SdrHdrEnhancementConfig, sdr_hdr_source_problem
from ..core.comfyui_hdr_resolution import PERFORMANCE, hdr_processing_mode


def configure_optional_runtime_features(worker, tools) -> None:
    """Ermittelt optionale SDR→HDR- und HDR10+-Generator-Capabilities."""
    options = worker._job_state.encoder_options

    libplacebo_available = ffmpeg_has_libplacebo(str(tools.ffmpeg))
    options["_sdr_hdr_libplacebo_available"] = bool(libplacebo_available)

    resolve_available = generator_executable_available(tools.davinci_resolve)
    options["_davinci_resolve_available"] = bool(resolve_available)

    _configure_hdr10plus_generator(worker, tools, options)


def _configure_hdr10plus_generator(worker, tools, options: dict) -> None:
    generator_enabled = bool(options.get("hdr10plus_generator_enabled", False))
    per_file_enabled = any(
        normalize_override_dict(raw).get("generate_hdr10plus") is True
        or file_override_may_enable_encoder_option(raw, "hdr10plus_generator_enabled")
        for raw in dict(getattr(worker._job_state, "file_overrides", {}) or {}).values()
    )
    generator_requested = bool(generator_enabled or per_file_enabled)
    generator_path = str(tools.hdr10plus_generator)
    generator_available = (
        generator_executable_available(generator_path) if generator_requested else False
    )
    generator_version = ""

    if generator_requested and generator_available:
        probe = HDR10PlusGeneratorClient(
            generator_path,
            worker=worker,
            log=worker.log,
            ffmpeg_path=getattr(tools, "ffmpeg", "ffmpeg"),
            ffprobe_path=getattr(tools, "ffprobe", "ffprobe"),
        ).probe_version()
        generator_available = bool(probe.success and probe.version)
        generator_version = probe.version if generator_available else ""
        if not generator_available:
            worker.log(
                "⚠️ Dragon HDR10+ Generator gefunden, aber --version liefert keinen gültigen JSON-Vertrag: "
                f"{probe.error or probe.message or 'unbekannter Fehler'}",
                "warn",
            )

    options["_hdr10plus_generator_available"] = bool(generator_requested and generator_available)
    options["_hdr10plus_generator_version"] = generator_version

    if generator_requested:
        request_source = (
            "globale/per-Datei-Einstellung"
            if generator_enabled and per_file_enabled
            else "per-Datei-Override"
            if per_file_enabled
            else "globale Einstellung"
        )
        if generator_available:
            worker.log(
                f"🧪 Dragon HDR10+ Generator bereit (Version {generator_version}, {request_source}).",
                "info",
            )
        else:
            worker.log(
                "⚠️ Dragon HDR10+ Generator angefordert, aber nicht verfügbar; bestehende HDR/DV-Pfade bleiben unverändert.",
                "warn",
            )



def configure_optional_file_runtime(worker, tools, media_info, codec: str, options: dict):
    """Probe ComfyUI only for a suitable file with an effective SDR→HDR request."""
    config = SdrHdrEnhancementConfig.from_encoder_options(options)
    effective_media = prepare_video_color(worker, tools, media_info, codec, options)
    if not config.enabled or config.backend != "comfyui":
        return effective_media
    if sdr_hdr_source_problem(effective_media, target_codec=codec, backend=config.backend, color_options=options):
        return restore_color_if_comfyui_unavailable(media_info, effective_media, options)
    if getattr(worker, "abort_requested", False):
        return restore_color_if_comfyui_unavailable(media_info, effective_media, options)
    try:
        configure_comfyui_runtime(worker, tools, options)
    except Exception as exc:
        options["_comfyui_backend_ready"] = False
        options["_comfyui_api_available"] = False
        options["_comfyui_model_error"] = str(exc)
        dispatch_log(worker.log, f"Optionale ComfyUI-Prüfung fehlgeschlagen: {exc}", "warn")
    if (hdr_processing_mode(options) != PERFORMANCE and not options.get("_comfyui_backend_ready")
            and not getattr(worker, "abort_requested", False)):
        detail = options.get("_comfyui_start_error") or options.get("_comfyui_model_error") or options.get("_comfyui_workflow_error")
        raise RuntimeError(detail or "ComfyUI ist für den gewählten HDR-Auflösungsmodus nicht bereit.")
    return restore_color_if_comfyui_unavailable(media_info, effective_media, options)


__all__ = ["configure_optional_runtime_features", "configure_optional_file_runtime"]
