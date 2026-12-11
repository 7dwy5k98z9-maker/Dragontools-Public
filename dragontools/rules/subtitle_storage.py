# -*- coding: utf-8 -*-
from __future__ import annotations

from ..core.models import SubtitleStream
from ..core.type_utils import _safe_bool
from .subtitle_ass_style import should_style_srt
from .subtitle_plan_models import MP4SubtitleStoragePlan, SubtitlePlan
from .subtitle_rule_config import IMAGE_SUBTITLE_CODECS, TEXT_SUBTITLE_CODECS
from .subtitle_selection import _dedupe_streams


def mp4_internal_subtitle_encoder(codec: str | None) -> str:
    """Keep existing MP4 timed text intact; convert other compatible text formats."""
    return "copy" if str(codec or "").strip().lower() in {"mov_text", "tx3g"} else "mov_text"


def mp4_sidecars_enabled(subtitle_rules: dict | None) -> bool:
    """Liefert die globale MP4-Sidecar-Einstellung mit Legacy-Fallback.

    ``dv_extract_external_subs`` war bis Schema v3 ausschließlich für DV-MP4
    zuständig. Beim Upgrade wird dessen Wert bewusst übernommen, damit sich das
    Verhalten bestehender Installationen nicht still ändert.
    """
    rules = subtitle_rules or {}
    if "mp4_sidecars_enabled" in rules:
        return _safe_bool(rules.get("mp4_sidecars_enabled"), True)
    if "dv_extract_external_subs" in rules:
        return _safe_bool(rules.get("dv_extract_external_subs"), True)
    return True


def additional_sidecars_enabled(subtitle_rules: dict | None) -> bool:
    """Ob ausgewählte Untertitel zusätzlich neben der Ausgabedatei landen."""
    rules = subtitle_rules or {}
    return _safe_bool(rules.get("additional_sidecars_enabled"), False)


def text_to_srt_sidecar_enabled(subtitle_rules: dict | None) -> bool:
    """Ob textbasierte Untertitel zusätzlich als SRT-Sidecar exportiert werden."""
    rules = subtitle_rules or {}
    return _safe_bool(
        rules.get("text_to_srt_sidecar_enabled", rules.get("ass_to_srt_sidecar_enabled")),
        False,
    )



def pgs_to_srt_enabled(subtitle_rules: dict | None) -> bool:
    """Ob ausgewählte PGS/SUP-Spuren zusätzlich per OCR als SRT erzeugt werden."""
    rules = subtitle_rules or {}
    return _safe_bool(rules.get("pgs_to_srt_enabled"), False)


def pgs_original_storage(subtitle_rules: dict | None) -> str:
    """Speicherziel für die unveränderte PGS-Originalspur.

    ``internal_mkv`` behält PGS bei MKV intern; bei MP4 ist technisch weiterhin
    ein Sidecar erforderlich. ``sidecar`` exportiert PGS auch bei MKV extern.
    """
    rules = subtitle_rules or {}
    value = str(rules.get("pgs_original_storage", "internal_mkv") or "internal_mkv").strip().lower()
    return value if value in {"internal_mkv", "sidecar"} else "internal_mkv"


def ass_to_srt_sidecar_enabled(subtitle_rules: dict | None) -> bool:
    """Kompatibilitätsalias für Regeln aus Schema 5."""
    return text_to_srt_sidecar_enabled(subtitle_rules)


def any_sidecar_export_enabled(subtitle_rules: dict | None, *, container: str = "mp4") -> bool:
    """Zentraler Schalter für Pipeline-Code, der nach dem Mux Sidecars exportiert."""
    target_container = str(container or "mkv").lower()
    if target_container in {"mp4", "m4v", "mov"}:
        return True
    return (
        additional_sidecars_enabled(subtitle_rules)
        or text_to_srt_sidecar_enabled(subtitle_rules)
        or pgs_to_srt_enabled(subtitle_rules)
        or pgs_original_storage(subtitle_rules) == "sidecar"
    )


def build_mp4_subtitle_storage_plan(
    plan: SubtitlePlan,
    *,
    subtitle_rules: dict | None,
    preserve_burn_candidate: bool = False,
) -> MP4SubtitleStoragePlan:
    """Teilt ausgewählte MP4-Untertitel in intern/extern auf.

    ``preserve_burn_candidate`` ist für Copy-/Remux-Pfade gedacht. Dort kann
    ein vom Regelwerk zum Burn-In bestimmter Track nicht eingebrannt werden und
    muss deshalb wie ein Keep-Track erhalten bleiben.
    """
    selected = list(plan.keep_streams)
    burn_sub = plan.burn_sub
    if (
        preserve_burn_candidate
        and burn_sub is not None
        and all(int(s.index) != int(burn_sub.index) for s in selected)
    ):
        selected.insert(0, burn_sub)
    selected = _dedupe_streams(selected)

    if mp4_sidecars_enabled(subtitle_rules):
        return MP4SubtitleStoragePlan((), tuple(selected))

    internal: list[SubtitleStream] = []
    external: list[SubtitleStream] = []
    for stream in selected:
        codec = str(getattr(stream, "codec", "") or "").strip().lower()
        if codec in IMAGE_SUBTITLE_CODECS or should_style_srt(codec, subtitle_rules):
            external.append(stream)
        elif codec in TEXT_SUBTITLE_CODECS:
            internal.append(stream)
        else:
            # Unbekannte Formate niemals blind in MP4 muxen. Der normale
            # Planner filtert sie bereits aus; diese Absicherung hält den
            # Containerpfad fail-safe.
            external.append(stream)

    return MP4SubtitleStoragePlan(tuple(internal), tuple(external))


def mkv_internal_subtitle_streams(streams, *, subtitle_rules=None, excluded_indices=(), keep_forced=False):
    """Apply the shared MKV storage policy to already selected tracks."""
    excluded = {int(index) for index in excluded_indices}
    pgs_sidecar = pgs_original_storage(subtitle_rules) == "sidecar"
    return [
        stream for stream in _dedupe_streams(list(streams))
        if int(stream.index) not in excluded
        and (keep_forced and stream.forced
             or not (pgs_sidecar and (stream.codec or "").lower() in {"hdmv_pgs_subtitle", "pgs"}))
    ]
