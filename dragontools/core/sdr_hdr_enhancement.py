from __future__ import annotations

from dataclasses import dataclass

from .codec_utils import encoder_10bit_filter_pixel_format
from .media_metadata import normalize_video_codec
from .type_utils import _safe_bool
from .comfyui_timing import source_cfr
from .comfyui_hdr_models import comfyui_backend_label
from .video_color import source_is_protected_hdr


@dataclass(frozen=True, slots=True)
class SdrHdrEnhancementConfig:
    enabled: bool = False
    contrast_recovery: float = 0.30
    backend: str = "ffmpeg"

    @classmethod
    def from_encoder_options(cls, options: dict | None) -> "SdrHdrEnhancementConfig":
        data = dict(options or {})
        try:
            contrast = float(data.get("sdr_hdr_contrast_recovery", 0.30))
        except (TypeError, ValueError):
            contrast = 0.30
        backend = str(data.get("sdr_hdr_backend", "ffmpeg") or "ffmpeg").strip().lower()
        return cls(
            enabled=_safe_bool(data.get("sdr_hdr_enabled", False), False),
            contrast_recovery=max(0.0, min(3.0, contrast)),
            backend=backend,
        )


@dataclass(frozen=True, slots=True)
class SdrHdrEnhancementDecision:
    requested: bool
    applied: bool
    reason: str
    filter_chain: tuple[str, ...] = ()


def _norm(value: object) -> str:
    return str(value or "").strip().lower().replace("_", "-").replace(" ", "")


def _resolve_matrix_label(media_info, video) -> str:
    """Return a matrix-coefficients label, never a generic pixel-family label.

    MediaInfo exposes both ``ColorSpace`` (often just ``YUV``) and the actual
    ``matrix_coefficients`` (for example ``BT.709``).  The latter must win;
    treating generic YUV/RGB as a matrix would reject otherwise valid SDR
    sources.
    """
    explicit = _norm(getattr(media_info, "matrix_coefficients", None))
    if explicit:
        return explicit

    fallback = _norm(getattr(video, "color_space", None))
    if fallback in {"", "yuv", "rgb", "gbr", "xyz"}:
        return ""
    return fallback


def source_is_supported_sdr_bt709(media_info) -> tuple[bool, str]:
    if media_info is None:
        return False, "Medienanalyse fehlt."
    if bool(getattr(media_info, "is_hdr", False)) or bool(getattr(media_info, "has_dv", False)):
        return False, "Quelle ist bereits HDR/Dolby Vision."
    if bool(getattr(media_info, "has_hdrplus", False)) or bool(getattr(media_info, "has_hdr10plus", False)):
        return False, "Quelle enthält bereits HDR10+."

    video = getattr(media_info, "primary_video", None)
    if video is None:
        return False, "Kein primärer Videostream vorhanden."

    primaries = _norm(getattr(video, "color_primaries", None))
    transfer = _norm(
        getattr(video, "color_transfer", None)
        or getattr(media_info, "transfer_characteristics", None)
    )
    matrix = _resolve_matrix_label(media_info, video)

    if primaries not in {"bt709", "bt.709"}:
        return False, f"BT.709-Primärfarben nicht eindeutig ({primaries or 'unbekannt'})."
    if transfer not in {"bt709", "bt.709"}:
        return False, f"BT.709-Transfer nicht eindeutig ({transfer or 'unbekannt'})."
    if matrix and matrix not in {"bt709", "bt.709"}:
        return False, f"BT.709-Matrix nicht eindeutig ({matrix})."
    return True, "SDR BT.709 eindeutig erkannt."


def build_sdr_to_hdr_filters(
    config: SdrHdrEnhancementConfig,
    encoder: str | dict | None = "nvenc",
) -> tuple[str, ...]:
    contrast = f"{config.contrast_recovery:.2f}"
    pixel_format = encoder_10bit_filter_pixel_format(encoder)
    inverse = (
        f"libplacebo=format={pixel_format}"
        ":colorspace=bt2020nc"
        ":color_primaries=bt2020"
        ":color_trc=smpte2084"
        ":range=tv"
        ":inverse_tonemapping=1"
        ":tonemapping=spline"
        ":gamut_mode=perceptual"
        f":contrast_recovery={contrast}"
    )
    setparams = (
        "setparams=range=limited"
        ":colorspace=bt2020nc"
        ":color_primaries=bt2020"
        ":color_trc=smpte2084"
    )
    return inverse, setparams


def sdr_hdr_source_problem(media_info, *, target_codec: str, backend: str, color_options=None) -> str:
    if normalize_video_codec(target_codec) not in {"hevc", "av1"}:
        return "SDR→HDR wird nur für H.265/HEVC und AV1 angeboten."

    options = color_options or {}
    if source_is_protected_hdr(media_info):
        return "Quelle enthält HDR-Signalisierung; SDR→HDR wird übersprungen."
    if options.get("_sdr_color_conflict"):
        return f"Widersprüchliche Farbparameter ({options['_sdr_color_conflict']})."
    if options.get("_sdr_color_incomplete"):
        return "Für SDR→HDR werden eindeutige Primärfarben, Transferfunktion, Matrix und Farbbereich benötigt."
    if backend != "ffmpeg" or not options.get("_sdr_hdr_native_color"):
        supported, reason = source_is_supported_sdr_bt709(media_info)
        if not supported:
            return reason

    if backend == "comfyui":
        video = getattr(media_info, "primary_video", None)
        frame_rate_mode = str(getattr(video, "frame_rate_mode", "") or "").strip().upper()
        if frame_rate_mode != "CFR":
            return (
                "ComfyUI unterstützt aktuell nur eindeutig erkannte CFR-Quellen; "
                f"Framerate-Modus ist {frame_rate_mode or 'unbekannt'}."
            )
        if source_cfr(media_info) is None:
            return "ComfyUI benötigt eine bekannte Quellframerate."
    return ""


def decide_sdr_hdr_enhancement(
    media_info,
    *,
    target_codec: str,
    encoder_options: dict | None,
) -> SdrHdrEnhancementDecision:
    config = SdrHdrEnhancementConfig.from_encoder_options(encoder_options)
    if not config.enabled:
        return SdrHdrEnhancementDecision(False, False, "deaktiviert")
    if config.backend not in {"ffmpeg", "davinci_free", "comfyui"}:
        return SdrHdrEnhancementDecision(True, False, f"Unbekanntes SDR→HDR-Backend: {config.backend}.")

    if problem := sdr_hdr_source_problem(media_info, target_codec=target_codec, backend=config.backend, color_options=encoder_options):
        return SdrHdrEnhancementDecision(True, False, problem)

    if config.backend == "davinci_free":
        available = _safe_bool((encoder_options or {}).get("_davinci_resolve_available", False), False)
        if not available:
            return SdrHdrEnhancementDecision(
                True, False,
                "DaVinci Resolve wurde als SDR→HDR-Backend gewählt, ist aber nicht verfügbar.",
            )
        return SdrHdrEnhancementDecision(
            True, False,
            "DaVinci Resolve Free ist als Backend vorbereitet, aber nicht automatisch ausführbar: "
            "die externe Remote-/Developer-Scripting-Steuerung wird nicht für Resolve Free vorausgesetzt.",
        )

    if config.backend == "comfyui":
        data = encoder_options or {}
        backend_label = comfyui_backend_label(data)
        if not _safe_bool(data.get("_comfyui_api_available", False), False):
            return SdrHdrEnhancementDecision(
                True, False,
                "ComfyUI wurde als SDR→HDR-Backend gewählt, aber die lokale API ist nicht erreichbar.",
            )
        if not _safe_bool(data.get("_comfyui_model_assets_ready", False), False):
            return SdrHdrEnhancementDecision(
                True, False,
                str(data.get("_comfyui_model_error") or "HDRTVDM-Modell/Checkpoint ist noch nicht eingerichtet."),
            )
        if not _safe_bool(data.get("_comfyui_required_nodes_available", False), False):
            return SdrHdrEnhancementDecision(
                True, False,
                f"ComfyUI ist erreichbar, aber die Nodes für {backend_label} fehlen.",
            )
        if not _safe_bool(data.get("_comfyui_workflow_valid", False), False):
            return SdrHdrEnhancementDecision(
                True, False,
                "ComfyUI ist erreichbar, aber der API-Workflow ist ungültig.",
            )
        return SdrHdrEnhancementDecision(
            True, True,
            f"SDR BT.709 wird über {backend_label} als vollständige Datei nach BT.2020/PQ konvertiert.",
        )

    if not _safe_bool((encoder_options or {}).get("_sdr_hdr_libplacebo_available", False), False):
        return SdrHdrEnhancementDecision(True, False, "FFmpeg/libplacebo ist nicht verfügbar.")
    return SdrHdrEnhancementDecision(
        True,
        True,
        "SDR wird mit FFmpeg/libplacebo nach BT.2020/PQ erweitert.",
        build_sdr_to_hdr_filters(config, encoder_options),
    )
