"""Global and profile settings for optional color analysis."""
from __future__ import annotations

from dataclasses import dataclass

from .settings_access import settings_bool, settings_int, settings_text
from .type_utils import _safe_bool, _safe_int
from .video_color import COLOR_PRESETS


COLOR_SAMPLE_SETTINGS = (("film", "Filme", 30), ("tv", "Serienepisoden", 10), ("anime", "Anime-Episoden", 10))
MANUAL_COLOR_FIELDS = {
    "primaries": ("Primärfarben", ("bt709", "bt470bg", "smpte170m", "smpte240m", "bt2020")),
    "transfer": ("Transferfunktion", ("bt709", "smpte170m", "smpte240m", "gamma22", "gamma28", "iec61966-2-1", "bt2020-10", "bt2020-12")),
    "matrix": ("Farbmatrix", ("bt709", "bt470bg", "smpte170m", "smpte240m", "bt2020nc", "bt2020c")),
    "range": ("Farbbereich", ("tv", "pc")),
}
COLOR_SETTING_KEYS = {
    "color_analysis_enabled": "video_color/analysis_enabled",
    "color_analysis_action": "video_color/analysis_action",
    "color_standardize_sdr": "video_color/standardize_sdr",
    "color_manual_source": "video_color/manual_source",
    "color_compare_original": "video_color/compare_original",
    **{f"color_samples_{kind}": f"video_color/samples_{kind}" for kind, _, _ in COLOR_SAMPLE_SETTINGS},
    **{f"color_manual_{name}": f"video_color/manual_{name}" for name in MANUAL_COLOR_FIELDS},
}
COLOR_ACTIONS = {"report": "Nur analysieren und protokollieren", "confident": "Fehlende Angaben bei hoher Plausibilität ergänzen",
    "manual": "Manuell gewählten Eingangsfarbraum verwenden"}
SDR_COLOR_TARGETS = {"original": "Originalfarbraum beibehalten", "auto": "Automatisch · BT.601 nach BT.709", "bt709": "BT.709 · Limited"}


@dataclass(frozen=True, slots=True)
class ColorSettings:
    enabled: bool = False
    action: str = "report"
    standardize: str = "original"
    manual: str = "bt709"
    compare_original: bool = False
    samples: int = 30
    overrides: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_options(cls, options, kind="film"):
        defaults = {k: n for k, _, n in COLOR_SAMPLE_SETTINGS}
        default = defaults.get(kind, 30)
        return cls(_safe_bool(options.get("color_analysis_enabled"), False),
            str(options.get("color_analysis_action") or "report"), str(options.get("color_standardize_sdr") or "original"),
            str(options.get("color_manual_source") or "bt709"), _safe_bool(options.get("color_compare_original"), False),
            max(1, min(120, _safe_int(options.get(f"color_samples_{kind}"), default) or default)),
            tuple((name, value) for name, (_, allowed) in MANUAL_COLOR_FIELDS.items()
                  if (value := options.get(f"color_manual_{name}")) in allowed))


def read_color_options(settings) -> dict:
    key = COLOR_SETTING_KEYS
    return {
        "color_analysis_enabled": settings_bool(settings, key["color_analysis_enabled"], False),
        "color_analysis_action": settings_text(settings, key["color_analysis_action"], "report", allowed=COLOR_ACTIONS),
        "color_standardize_sdr": settings_text(settings, key["color_standardize_sdr"], "original", allowed=SDR_COLOR_TARGETS),
        "color_manual_source": settings_text(settings, key["color_manual_source"], "bt709", allowed=COLOR_PRESETS),
        "color_compare_original": settings_bool(settings, key["color_compare_original"], False),
        **{f"color_samples_{kind}": settings_int(settings, key[f"color_samples_{kind}"], default, minimum=1, maximum=120)
            for kind, _, default in COLOR_SAMPLE_SETTINGS},
        **{f"color_manual_{name}": settings_text(settings, key[f"color_manual_{name}"], allowed=allowed)
            for name, (_, allowed) in MANUAL_COLOR_FIELDS.items()},
    }
