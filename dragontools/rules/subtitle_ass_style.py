"""Settings and routing for styled ASS generated from SubRip tracks."""

from ..core.type_utils import _safe_bool, _safe_int
from ..subtitle.converter import build_ass_style


SRT_CODECS = frozenset({"srt", "subrip"})
ASS_STYLE_PRESETS = {
    "standard": {"outline": 2, "shadow": 0, "bold": False},
    "shaded": {"outline": 2, "shadow": 2, "bold": False},
    "contrast": {"outline": 4, "shadow": 2, "bold": True},
}


def normalize_ass_style(value):
    raw = value if isinstance(value, dict) else {}
    preset = str(raw.get("preset") or "standard")
    if preset not in ASS_STYLE_PRESETS:
        preset = "standard"
    defaults = ASS_STYLE_PRESETS[preset]
    return {
        "enabled": _safe_bool(raw.get("enabled"), False),
        "preset": preset,
        "font_family": str(raw.get("font_family") or "Arial").strip() or "Arial",
        "font_size": max(8, min(200, _safe_int(raw.get("font_size"), 22))),
        "alignment": max(1, min(9, _safe_int(raw.get("alignment"), 2))),
        "margin": max(0, min(400, _safe_int(raw.get("margin"), 24))),
        "outline": max(0, min(12, _safe_int(raw.get("outline"), defaults["outline"]))),
        "shadow": max(0, min(12, _safe_int(raw.get("shadow"), defaults["shadow"]))),
        "bold": _safe_bool(raw.get("bold"), defaults["bold"]),
        "italic": _safe_bool(raw.get("italic"), False),
    }


def should_style_srt(codec, subtitle_rules):
    style = (subtitle_rules or {}).get("srt_to_ass")
    return (
        isinstance(style, dict)
        and _safe_bool(style.get("enabled"), False)
        and str(codec or "").strip().lower() in SRT_CODECS
    )


def render_ass_style(value):
    style = normalize_ass_style(value)
    return build_ass_style(
        style["font_family"], style["font_size"], alignment=style["alignment"],
        margin=style["margin"], outline=style["outline"], shadow=style["shadow"],
        bold=style["bold"], italic=style["italic"],
    )
