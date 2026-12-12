from __future__ import annotations

from pathlib import Path
from typing import Any

from .batch_preflight_formatting import _bitrate_label, _channel_label, _stream_list_label, _text, _value
from .rules_preview_common import preview_uses_strip_only

OLD_CONTAINER_EXTENSIONS = {
    ".avi", ".divx", ".flv", ".m2ts", ".mpeg", ".mpg", ".mts", ".ogm", ".ts", ".vob", ".wmv",
}

def _pipeline_reason(preview: dict[str, Any]) -> str:
    container = _text(preview.get("target_container"), "?")
    if preview_uses_strip_only(preview):
        return f"Strip-Only: Video-Stream-Copy nach .{container}. Audio und Untertitel folgen den Regeln."
    pipeline = str(_value(preview.get("pipeline") or "standard")).lower()
    source_codec = _text(preview.get("source_codec"), "?").upper()
    labels = {
        "dv": f"Pipeline: Dolby Vision wird erhalten; deshalb Sonderpfad DV -> .{container}.",
        "av1_dv": f"Pipeline: AV1 Dolby Vision Profile 10 (Beta) -> .{container}.",
        "hdrplus": f"Pipeline: HDR10+ wird erhalten; deshalb Sonderpfad HDR10+ -> .{container}.",
        "av1_hdrplus": f"Pipeline: AV1 HDR10+ (Beta) -> .{container}.",
    }
    return labels.get(
        pipeline,
        f"Pipeline: Standardpfad -> .{container} (Quellcodec {source_codec}).",
    )


def _append_encoder_override_reason(reasons: list[str], overrides: dict[str, Any]) -> None:
    manual_encoder = overrides.get("encoder_override")
    if not isinstance(manual_encoder, dict):
        return
    encoder = _text(manual_encoder.get("encoder"), "?").upper()
    quality = manual_encoder.get("quality", manual_encoder.get("crf"))
    scale = _text(manual_encoder.get("scale_mode") or manual_encoder.get("scale"), "original")
    q_label = {"NVENC": "CQ", "QSV": "Q", "AMF": "QP"}.get(encoder, "CRF")
    quality_text = f", {q_label} {quality}" if quality is not None else ""
    reasons.append(f"Override: Encoder/Skalierung = {encoder}{quality_text}, {scale}.")


def _append_hdr_reasons(reasons: list[str], preview: dict[str, Any]) -> None:
    if preview.get("generate_hdr10plus"):
        reasons.append(f"HDR10+ Profil {preview.get('hdr10plus_profile', 'A')} wird aus der fertigen PQ-Ausgabe erzeugt.")
    elif preview.get("hdr10plus_pending_sdr_hdr"):
        reasons.append(f"HDR10+ Profil {preview.get('hdr10plus_profile', 'A')} ist nach erfolgreicher SDR→HDR-Konvertierung vorgesehen.")
    elif preview.get("effective_hdr10plus_generator_enabled") and preview.get("hdr10plus_generation_reason"):
        reasons.append(str(preview["hdr10plus_generation_reason"]))
    if preview.get("generate_dv81"):
        reasons.append("Dolby Vision 8.1 wird aus der fertigen PQ-Ausgabe erzeugt.")
    elif preview.get("dv81_pending_sdr_hdr"):
        reasons.append("Dolby Vision 8.1 ist nach erfolgreicher SDR→HDR-Konvertierung vorgesehen.")
    elif preview.get("dv81_generation_reason"):
        reasons.append(f"Dolby Vision 8.1 übersprungen. {preview['dv81_generation_reason']}")
    if preview.get("sdr_hdr_requested"):
        backend = _text(preview.get("sdr_hdr_backend"), "ffmpeg")
        reason = _text(preview.get("sdr_hdr_reason"), "")
        if preview_uses_strip_only(preview):
            reasons.append(f"SDR→HDR: {reason}")
        elif preview.get("sdr_hdr_applied"):
            reasons.append(f"SDR→HDR: {backend} wird angewendet. {reason}".strip())
        elif preview.get("sdr_hdr_capability_known"):
            reasons.append(f"SDR→HDR: angefordert, aber nicht anwendbar. {reason}".strip())
        else:
            reasons.append(
                f"SDR→HDR mit {backend} ist angefordert. Das Backend wird bei der Verarbeitung der Datei geprüft."
            )
    ignored_hdr = {str(value).lower() for value in preview.get("ignored_hdr") or []}
    if "dv" in ignored_hdr:
        reasons.append("HDR/DV: Dolby Vision wurde erkannt, kann in diesem Pfad aber nicht erhalten werden.")
    if "hdr10plus" in ignored_hdr:
        reasons.append("HDR/DV: HDR10+ wurde erkannt, kann in diesem Pfad aber nicht erhalten werden.")


def _append_audio_reasons(reasons: list[str], preview: dict[str, Any]) -> None:
    audio = dict(preview.get("audio") or {})
    selected_audio = [dict(entry) for entry in audio.get("selected_streams") or []]
    excluded_audio = list(audio.get("excluded_streams") or [])
    if not selected_audio:
        if int(audio.get("source_count") or 0) > 0:
            reasons.append("Audio: Keine Spur ausgewählt, weil die Audioregeln keinen Treffer liefern.")
        else:
            reasons.append("Audio: Keine Audiospur in der Quelle erkannt.")

    mode = _text(audio.get("override_mode"), "auto")
    prefix = "Datei-Override" if mode == "custom" else "Audioregel"
    for entry in selected_audio[:4]:
        lang = _text(entry.get("language"), "und")
        source = (
            f"Audio #{_text(entry.get('index'), '?')}: {lang}, "
            f"{_text(entry.get('source_codec'), '?')} {_channel_label(entry.get('source_channels'))}"
        )
        if entry.get("decision") == "copy":
            bitrate = _bitrate_label(entry.get("source_bitrate"))
            suffix = f", {bitrate}" if bitrate else ""
            reasons.append(f"{prefix}: {source}{suffix} wird kopiert.")
        else:
            bitrate = _bitrate_label(entry.get("target_bitrate"))
            suffix = f" {bitrate}" if bitrate else ""
            target = (
                f"{_text(entry.get('target_codec'), '?').upper()} "
                f"{_channel_label(entry.get('target_channels'))}{suffix}"
            )
            extra = " als zusätzlicher Stereo-Downmix" if entry.get("is_extra_stereo") else ""
            reasons.append(f"{prefix}: {source} wird zu {target} konvertiert{extra}.")
        reasons.extend(entry.get("reasons") or ())
        if entry.get("default"):
            reasons.append(f"Standard-Tonspur #{entry['index']} ({lang}).")
    remaining_audio = len(selected_audio) - 4
    if remaining_audio > 0:
        reasons.append(f"Audio: +{remaining_audio} weitere ausgewählte Spur(en).")
    for entry in excluded_audio[:4]:
        reasons.append(f"Tonspur #{entry['index']} ({entry['language']}) entfällt. {entry['reason']}")
    if len(excluded_audio) > 4:
        reasons.append(f"Weitere verworfene Tonspuren: {len(excluded_audio) - 4}.")


def _append_subtitle_reasons(reasons: list[str], preview: dict[str, Any]) -> None:
    subs = dict(preview.get("subtitles") or {})
    if int(subs.get("source_count") or 0) <= 0:
        reasons.append("Untertitel: Keine Untertitelquelle erkannt.")
        return

    sub_prefix = "Datei-Override" if subs.get("override_mode") == "custom" else "Untertitelregel"
    burn = dict(subs.get("burn_candidate") or {}) if subs.get("burn_in") else {}
    if burn:
        reasons.append(
            f"{sub_prefix}: Burn-in gewinnt mit #{_text(burn.get('index'), '?')} "
            f"{_text(burn.get('language'), 'und')}/{_text(burn.get('codec'), '?')}"
            f"{' forced' if burn.get('forced') else ''}."
        )
    else:
        blocked = str(subs.get("burn_blocked_reason") or "")
        blocked_reasons = {
            "ambiguous": "Untertitelregel: Forced-Burn-In bleibt offen, weil mehrere gleich gute Kandidaten existieren.",
            "auto_burn_disabled": "Untertitelregel: automatischer Forced-Burn-In ist deaktiviert.",
            "no_audio_for_burn_language": "Untertitelregel: kein Burn-in, weil keine passende Audio-Sprache vorhanden ist.",
        }
        reasons.append(blocked_reasons.get(blocked, "Untertitelregel: kein Burn-in-Kandidat gewählt."))

    if not subs.get("container_copy_supported", True):
        candidates = [dict(entry) for entry in subs.get("external_export_candidates") or []]
        if subs.get("external_export_enabled", True):
            reasons.append(
                "Untertitel: Zielcontainer übernimmt Untertitel nicht intern; "
                f"externe Sidecars: {_stream_list_label(candidates)}."
            )
        else:
            reasons.append("Untertitel: externe Sidecars sind für diesen Pfad deaktiviert.")
    else:
        candidates = [dict(entry) for entry in subs.get("stream_copy_candidates") or []]
        if candidates:
            reasons.append(
                "Untertitelregel: Stream-Copy nach Sprache/Format/Limit: "
                f"{_stream_list_label(candidates)}."
            )
        else:
            reasons.append("Untertitelregel: keine kompatiblen Untertitel zum Kopieren ausgewählt.")
    _append_subtitle_sidecar_reasons(reasons, subs, sub_prefix)


def _append_file_override_reasons(reasons: list[str], overrides: dict[str, Any]) -> None:
    profile = overrides.get("encoder_profile")
    if isinstance(profile, dict):
        label = _text(profile.get("label") or profile.get("key"), "")
        if label:
            reasons.append(f"Profil: Datei nutzt Encoder-Profil '{label}'.")
    if overrides.get("audio_mode") == "custom":
        reasons.append("Override: Audioentscheidung kommt aus der Datei-Einstellung.")
    if overrides.get("subtitle_mode") == "custom":
        reasons.append("Override: Untertitelentscheidung kommt aus der Datei-Einstellung.")


def _append_output_reasons(
    reasons: list[str],
    preview: dict[str, Any],
    fs_info: dict[str, Any] | None,
) -> None:
    move = dict(preview.get("move") or {})
    planned = _text(move.get("planned_target"), "")
    if planned:
        reasons.append(f"Verschieben: Zielordner ist geplant: {planned}")
    final_path = _text((fs_info or {}).get("final_output_path") or (fs_info or {}).get("output_path"), "")
    if final_path:
        reasons.append(f"Ausgabe: geplante Datei {Path(final_path).name}.")


def _decision_reasons(preview: dict[str, Any], fs_info: dict[str, Any] | None = None) -> list[str]:
    if preview.get("pipeline") == "move_only":
        reasons = ["Originaldatei und vorhandene Begleitdateien zum Verschieben bereitstellen."]
        _append_output_reasons(reasons, preview, fs_info)
        return reasons
    reasons = [_pipeline_reason(preview)]
    overrides = dict(preview.get("overrides") or {})
    if not preview_uses_strip_only(preview):
        _append_encoder_override_reason(reasons, overrides)
    reasons.extend(preview.get("video_rate_details") or ())
    _append_hdr_reasons(reasons, preview)
    _append_audio_reasons(reasons, preview)
    _append_subtitle_reasons(reasons, preview)
    _append_file_override_reasons(reasons, overrides)
    _append_output_reasons(reasons, preview, fs_info)
    return reasons

def _append_subtitle_sidecar_reasons(reasons: list[str], subs: dict[str, Any], sub_prefix: str) -> None:
    for key, target in (("styled_ass_internal", "eingebettet"), ("styled_ass_external", "als Sidecar")):
        styled = list(subs.get(key) or ())
        if styled:
            reasons.append(f"SRT → ASS ({target}): {_stream_list_label(styled)}.")
    native = [dict(entry) for entry in subs.get("native_sidecar_candidates") or []]
    text_srt = [dict(entry) for entry in subs.get("text_to_srt_candidates") or []]
    additional_enabled = bool(subs.get("additional_sidecars_enabled"))
    mp4_enabled = bool(subs.get("mp4_sidecars_enabled"))
    text_srt_enabled = bool(subs.get("text_to_srt_sidecar_enabled"))

    if native:
        if mp4_enabled and additional_enabled:
            label = "MP4-/zusätzliche Sidecar-Regel"
        elif mp4_enabled:
            label = "MP4-Sidecar-Regel"
        else:
            label = "Zusätzliche Sidecar-Regel"
        reasons.append(f"{label}: {_stream_list_label(native)} wird extern gespeichert.")
    elif additional_enabled:
        reasons.append(
            f"{sub_prefix}: zusätzliche Sidecar-Regel ist aktiv, "
            "aber keine ausgewählte Untertitelspur passt."
        )

    if text_srt:
        reasons.append(
            "Text-zu-SRT-Regel: "
            f"{_stream_list_label(text_srt)} wird zusätzlich als SRT-Sidecar gespeichert."
        )
    elif text_srt_enabled:
        reasons.append(
            "Text-zu-SRT-Regel: aktiv, aber keine ausgewählte textbasierte "
            "Untertitelspur ist verfügbar."
        )


def _warnings_for(path: str, preview: dict[str, Any]) -> tuple[list[str], bool]:
    if preview.get("pipeline") == "move_only":
        return [], False
    warnings: list[str] = []
    error = False

    warnings.extend(str(w) for w in preview.get("analysis_warnings") or [] if w)
    warnings.extend(str(w) for w in preview.get("capability_warnings") or [] if w)
    if error := preview.get("video_rate_error"):
        warnings.append(str(error))
    overrides = dict(preview.get("overrides") or {})
    warnings.extend(str(w) for w in overrides.get("_warnings") or [] if w)

    video = dict(preview.get("video") or {})
    if not video.get("available", True):
        warnings.append("Kein Videostream erkannt.")
        error = True

    audio = dict(preview.get("audio") or {})
    audio_source_count = int(audio.get("source_count") or 0)
    audio_selection_count = int(audio.get("selection_count") or 0)
    if audio_source_count <= 0:
        warnings.append("Keine Audioquelle erkannt.")
    elif audio_selection_count <= 0:
        warnings.append("Audioregeln wählen keine Spur aus.")

    _append_hdr_warnings(warnings, preview)

    subs = dict(preview.get("subtitles") or {})
    if subs.get("burn_blocked_reason") == "ambiguous":
        warnings.append("Forced-Burn-In ist mehrdeutig und wird nicht automatisch gewählt.")
    if subs.get("burn_blocked_reason") == "forced_full_sub_suspected":
        warnings.append(
            "Forced-Burn-In wurde wegen Full-Sub-Verdacht blockiert; "
            "die Spur wird zusätzlich behalten/exportiert."
        )
    for warning in list(subs.get("burn_warnings") or []):
        warnings.append(str(warning))

    warnings.extend(_strip_only_warnings(preview))

    suffix = Path(path).suffix.lower()
    if suffix in OLD_CONTAINER_EXTENSIONS:
        warnings.append(f"Altes/empfindliches Quellformat erkannt ({suffix}).")

    return warnings, error


def _strip_only_warnings(preview: dict[str, Any]) -> list[str]:
    if not preview_uses_strip_only(preview):
        return []

    warnings: list[str] = []
    video = dict(preview.get("video") or {})
    container = _text(preview.get("target_container"), "mkv").lower()
    subs = dict(preview.get("subtitles") or {})

    if video.get("has_dv"):
        warnings.append(
            "Strip-Only: Dolby Vision wird nur als vorhandener Videostream übernommen; "
            "keine DV-Profilkonvertierung, kein RPU-Editor und keine neue DV-Injection."
        )
    if video.get("has_hdr10plus"):
        warnings.append(
            "Strip-Only: HDR10+ wird nur als vorhandener Videostream übernommen; "
            "keine HDR10+-Extraktion oder neue Metadaten-Injection."
        )
    if container == "mp4" and int(subs.get("source_count") or 0) > 0:
        warnings.append(
            "Strip-Only + MP4: interne Untertitel sind je nach Format nicht MP4-kompatibel "
            "(z. B. PGS/ASS/VobSub). Bei Fehlern MKV oder externe Untertitel nutzen."
        )
    if subs.get("burn_in_skipped") or subs.get("burn_in"):
        warnings.append(
            "Strip-Only: Burn-In ist nicht möglich. Die ausgewählte Spur wird "
            "gemäß Ausgabecontainer und Untertitelregeln behandelt."
        )

    return warnings


def _append_hdr_warnings(warnings: list[str], preview: dict[str, Any]) -> None:
    archive_reason = preview.get("archive_reason")
    if archive_reason:
        warnings.append(str(archive_reason))

    ignored_hdr = set(str(v).lower() for v in preview.get("ignored_hdr") or [])
    source_codec = _text(preview.get("source_codec"), "unbekannt").upper()
    if "dv" in ignored_hdr:
        warnings.append(f"Dolby Vision wird mit Quellcodec {source_codec} nicht erhalten.")
    if "hdr10plus" in ignored_hdr:
        warnings.append(f"HDR10+ wird mit Quellcodec {source_codec} nicht erhalten.")

