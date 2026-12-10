# -*- coding: utf-8 -*-
"""Language-aware audio stream selection policy."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core.lang_codes import canonical_lang, language_matches, normalize_language_priority
from ..core.models import AudioStream
from .audio_rule_basics import _DEFAULT_RULES, normalize_audio_codec, safe_int
from .audio_rule_migration import migrate_audio_rules
from .audio_rule_repository import _load_rules
from .audio_transcode_policy import audio_channel_bitrate_floor, audio_transcode_decision

_COMMENTARY_MARKERS = (
    "commentary", "comment", "director", "regisseur", "kommentar",
    "audiokommentar", "audio commentary",
)

_DESCRIPTIVE_MARKERS = (
    "descriptive", "description", "audiodescription", "audio description",
    "audiodeskription", "hörfilm", "hoerfilm", "barrierefrei",
)

_AUDIO_CODEC_RANK = {
    "truehd": 0,
    "dts-hd ma": 1,
    "dts-hd hra": 2,
    "dts": 3,
    "flac": 4,
    "pcm": 5,
    "eac3": 6,
    "ac3": 7,
    "aac": 8,
    "mp3": 9,
    "mp2": 10,
}

AudioOutput = tuple[bool, str, int, int]

def _stream_text(stream: AudioStream) -> str:
    return " ".join(
        str(value).strip().lower()
        for value in (getattr(stream, "title", None), getattr(stream, "language", None))
        if str(value or "").strip()
    )


def _has_any_marker(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def _role_exclusion_reason(stream: AudioStream, rules: dict[str, Any]) -> str:
    text = _stream_text(stream)
    if rules.get("ignore_commentary_tracks", True) and _has_any_marker(text, _COMMENTARY_MARKERS):
        return "Die Audioregel überspringt Kommentarspuren."
    if rules.get("ignore_descriptive_audio", True) and _has_any_marker(text, _DESCRIPTIVE_MARKERS):
        return "Die Audioregel überspringt Audiodeskription."
    return ""


def _should_skip_for_language_rules(stream: AudioStream, rules: dict[str, Any]) -> bool:
    return bool(_role_exclusion_reason(stream, rules))


def _sort_audio_candidates(
    streams: list[AudioStream], rules: dict[str, Any],
    output: Callable[[AudioStream], AudioOutput] | None,
) -> list[AudioStream]:
    if len(streams) < 2:
        return streams

    def priority(stream: AudioStream):
        source_channels = safe_int(stream.channels, 0)
        source_bitrate = safe_int(stream.bitrate, 0)
        if output is None:
            _, target, _ = audio_transcode_decision(stream, rules)
            target_channels = safe_int(target.get("channels"), source_channels)
        else:
            _, _, target_channels, _ = output(stream)
        return (
            0 < source_bitrate < audio_channel_bitrate_floor(source_channels, rules),
            -target_channels,
            -source_channels,
            -source_bitrate,
            _AUDIO_CODEC_RANK.get(normalize_audio_codec(getattr(stream, "codec", "")), 50),
            int(getattr(stream, "index", 0)),
        )

    return sorted(streams, key=priority)


def _track_role(stream: AudioStream) -> tuple[bool, bool, bool]:
    text = _stream_text(stream)
    return (_has_any_marker(text, _COMMENTARY_MARKERS),
            _has_any_marker(text, _DESCRIPTIVE_MARKERS), bool(getattr(stream, "forced", False)))


def _prefer_equivalent_copies(
    ranked: list[AudioStream], output: Callable[[AudioStream], AudioOutput],
    limit: int, selection_notes: dict[int, str] | None,
    excluded_reasons: dict[int, str] | None,
) -> list[AudioStream]:
    if len(ranked) < 2:
        return ranked
    layouts = {
        stream.index: (stream.channels, getattr(stream, "channel_layout", None) or "", _track_role(stream))
        for stream in ranked
    }
    outputs = {stream.index: output(stream) for stream in ranked}
    copies = {}
    for stream in ranked:
        transcode, codec, channels, bitrate = outputs[stream.index]
        if not transcode and bitrate > 0:
            copies.setdefault((layouts[stream.index], codec, channels, bitrate), stream)

    ordered = []
    replacements = {}
    for stream in ranked:
        transcode, codec, channels, bitrate = outputs[stream.index]
        if transcode:
            copy = copies.get((layouts[stream.index], codec, channels, bitrate))
            if copy is not None:
                ordered.append(copy)
                if selection_notes is not None or excluded_reasons is not None:
                    replacements[stream.index] = copy.index
        ordered.append(stream)
    preferred = _dedupe_audio_streams(ordered)
    if selection_notes is not None or excluded_reasons is not None:
        selected = {stream.index for stream in preferred[:limit]}
        for stream in ranked[:limit]:
            index = stream.index
            copy_index = replacements.get(index)
            if index not in selected and copy_index in selected:
                if selection_notes is not None:
                    selection_notes.setdefault(copy_index, (
                        f"Die vorhandene Spur erreicht das gleiche Audioziel wie Stream {index} "
                        "und spart dessen Konvertierung."
                    ))
                if excluded_reasons is not None:
                    excluded_reasons[index] = f"Spur #{copy_index} erreicht dasselbe Audioziel per Stream-Copy."
    if selection_notes is not None:
        for stream in preferred[:limit]:
            if outputs[stream.index][0]:
                reason = _copy_alternative_note(stream, ranked, selected, outputs, layouts)
                if reason:
                    selection_notes[stream.index] = reason
    return preferred


def _copy_alternative_note(stream, ranked, selected, outputs, layouts) -> str:
    _, codec, channels, bitrate = outputs[stream.index]
    source_channels, layout, role = layouts[stream.index]
    for candidate in ranked:
        if candidate.index in selected:
            continue
        transcode, other_codec, other_channels, other_bitrate = outputs[candidate.index]
        if transcode or (other_codec, other_channels) != (codec, channels):
            continue
        other_source_channels, other_layout, other_role = layouts[candidate.index]
        if (other_source_channels, other_role) != (source_channels, role):
            continue
        reason = _copy_mismatch(layout, other_layout, bitrate, other_bitrate)
        if reason:
            return f"Stream {candidate.index} kommt als Ersatz nicht infrage. {reason}"
    return ""


def _copy_mismatch(layout: str, other_layout: str, bitrate: int, other_bitrate: int) -> str:
    if layout != other_layout:
        if not layout or not other_layout:
            return "Bei einer der beiden Spuren fehlt die Kanalbelegung."
        return f"Die Kanalbelegungen unterscheiden sich ({layout} und {other_layout})."
    if other_bitrate <= 0:
        return "Die Bitrate der vorhandenen Spur ist unbekannt."
    if bitrate != other_bitrate:
        return f"Die vorhandene Spur hat {other_bitrate / 1000:g} statt {bitrate / 1000:g} kbit/s."
    return ""


def _dedupe_audio_streams(streams: list[AudioStream]) -> list[AudioStream]:
    seen: set[int] = set()
    unique: list[AudioStream] = []
    for stream in streams:
        idx = int(getattr(stream, "index", len(seen)))
        if idx in seen:
            continue
        unique.append(stream)
        seen.add(idx)
    return unique


def _fallback_audio_streams(
    eligible_streams: list[AudioStream],
    rules: dict[str, Any],
    output: Callable[[AudioStream], AudioOutput] | None,
    selection_notes: dict[int, str] | None,
    excluded_reasons: dict[int, str] | None,
) -> list[AudioStream]:
    policy = str(rules.get("fallback_if_no_priority_match", "keep_all")).strip().lower()
    # Explicit exclusions (commentary / descriptive audio) are hard filters.
    # Re-introducing the original stream list here would silently undo the
    # user's "ignore" settings exactly when every stream is excluded.
    if policy == "keep_none":
        if excluded_reasons is not None:
            excluded_reasons.update((stream.index, "Keine bevorzugte Sprache gefunden. Die Rückfallregel übernimmt keine Spur.")
                                    for stream in eligible_streams)
        return []
    if policy == "keep_first":
        if excluded_reasons is not None and eligible_streams:
            first = eligible_streams[0]
            excluded_reasons.update((stream.index, f"Die Rückfallregel übernimmt nur die erste Spur #{first.index}.")
                                    for stream in eligible_streams[1:])
        return eligible_streams[:1]
    if policy == "keep_best":
        ranked = _sort_audio_candidates(eligible_streams, rules, output)
        if ranked:
            if selection_notes is not None:
                selection_notes[ranked[0].index] = (
                    "Keine bevorzugte Sprache gefunden. Beste verfügbare Tonspur ausgewählt."
                )
            if excluded_reasons is not None:
                _record_rank_exclusions(ranked, 1, rules, excluded_reasons, fallback=True)
        return ranked[:1]
    if selection_notes is not None:
        for stream in eligible_streams:
            selection_notes[stream.index] = "Keine bevorzugte Sprache gefunden. Die Rückfallregel übernimmt alle verfügbaren Spuren."
    return list(eligible_streams)


def _record_rank_exclusions(ranked, limit, rules, excluded_reasons, *, fallback=False):
    last_selected = ranked[limit - 1]
    reason = (
        f"Die Rückfallregel übernimmt nur die beste Spur #{last_selected.index}."
        if fallback else
        f"Das Limit je Sprache ist erreicht. Spur #{last_selected.index} hat Vorrang."
    )
    for stream in ranked[limit:]:
        bitrate = safe_int(stream.bitrate, 0)
        floor = audio_channel_bitrate_floor(safe_int(stream.channels, 0), rules)
        bitrate_reason = ""
        if 0 < bitrate < floor:
            bitrate_reason = f" Die Quellbitrate von {bitrate / 1000:g} kbit/s liegt unter der Mindestbitrate von {floor / 1000:g} kbit/s."
        excluded_reasons.setdefault(stream.index, reason + bitrate_reason)


def _record_language_exclusions(eligible_streams, seen_indices, priority, excluded_reasons):
    for stream in eligible_streams:
        if stream.index in seen_indices or stream.index in excluded_reasons:
            continue
        language_in_priority = any(language_matches(stream.language, lang) for lang in priority)
        excluded_reasons[stream.index] = (
            "Das Limit für die Anzahl der Sprachen ist erreicht."
            if language_in_priority else "Die Sprache steht nicht in der Audio-Prioritätenliste."
        )


def choose_audio_stream(
    streams: list[AudioStream],
    rules: dict | None = None,
) -> AudioStream | None:
    """Wählt die beste Audio-Spur nach Sprach-Präferenz (erste Spur, Single-Track API)."""
    result = choose_audio_streams(streams, rules)
    return result[0] if result else None


def choose_audio_streams(
    streams: list[AudioStream],
    rules: dict | None = None,
    *,
    output: Callable[[AudioStream], AudioOutput] | None = None,
    selection_notes: dict[int, str] | None = None,
    excluded_reasons: dict[int, str] | None = None,
) -> list[AudioStream]:
    """
    Wählt Audio-Spuren nach der klickbaren Sprach-Priorität aus.

    max_languages begrenzt die Anzahl der Sprachgruppen, tracks_per_language
    die Spuren je Sprache. Alte preferred/fallback/max_tracks-Regeln werden
    vorher in dieses Schema migriert.
    """
    if not streams:
        return []

    if rules is None:
        rules = _load_rules()
    else:
        rules = migrate_audio_rules(rules)

    priority = normalize_language_priority(rules.get("language_priority")) or list(_DEFAULT_RULES["language_priority"])
    max_languages = max(0, safe_int(rules.get("max_languages", rules.get("max_tracks", 1)), 1))
    tracks_per_language = max(0, safe_int(rules.get("tracks_per_language", 1), 1))
    eligible_streams = []
    for stream in streams:
        reason = _role_exclusion_reason(stream, rules)
        if not reason:
            eligible_streams.append(stream)
        elif excluded_reasons is not None:
            excluded_reasons[stream.index] = reason

    selected: list[AudioStream] = []
    seen_indices: set[int] = set()

    def _add(s: AudioStream) -> None:
        if s.index in seen_indices:
            return
        selected.append(s)
        seen_indices.add(s.index)

    matched_languages = 0
    for lang in priority:
        matches = [
            stream for stream in eligible_streams
            if language_matches(getattr(stream, "language", None), lang)
        ]
        if not matches:
            continue

        matched_languages += 1
        limit = None if tracks_per_language == 0 else tracks_per_language
        ranked = _sort_audio_candidates(matches, rules, output)
        if output is not None and limit is not None and len(ranked) > limit:
            ranked = _prefer_equivalent_copies(ranked, output, limit, selection_notes, excluded_reasons)
        if excluded_reasons is not None and limit is not None and len(ranked) > limit:
            _record_rank_exclusions(ranked, limit, rules, excluded_reasons)
        for stream in ranked[:limit]:
            _add(stream)

        if max_languages > 0 and matched_languages >= max_languages:
            break

    if not selected:
        selected = _fallback_audio_streams(eligible_streams, rules, output, selection_notes, excluded_reasons)
        return _dedupe_audio_streams(selected)

    if excluded_reasons is not None:
        _record_language_exclusions(eligible_streams, seen_indices, priority, excluded_reasons)

    return _dedupe_audio_streams(selected)


def unknown_audio_streams_without_priority_match(
    streams: list[AudioStream], rules: dict | None = None,
) -> list[AudioStream]:
    """Return eligible unknown tracks only when rule selection needs recovery.

    Disable the fallback for this check: keep_all/keep_first can return tracks
    without having found any of the requested languages.
    """
    resolved = _load_rules() if rules is None else migrate_audio_rules(rules)
    strict = {**resolved, "fallback_if_no_priority_match": "keep_none"}
    if choose_audio_streams(streams, strict):
        return []
    return [
        stream for stream in streams
        if canonical_lang(getattr(stream, "language", None)) in {"", "und", "unk", "unknown", "undefined"}
        and not _should_skip_for_language_rules(stream, resolved)
    ]
