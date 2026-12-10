from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core.lang_codes import canonical_lang
from ..core.models import AudioStream
from .audio_selection import AudioOutput
from .audio_transcode_policy import audio_transcode_decision
from .audio_rules import (
    choose_audio_streams,
    default_transcode_target,
    normalize_audio_codec,
    safe_int,
)


MP4_COMPATIBLE_AUDIO_CODECS: frozenset[str] = frozenset({"aac", "ac3", "eac3"})


def build_custom_track_map(
    override: dict[str, Any],
    *,
    audio_mode: str,
    audio_streams: list[AudioStream] | None = None,
) -> dict[int, dict[str, Any]]:
    """Normalize per-track custom entries into a current stream-index mapping.

    New overrides carry a small source identity.  If ffmpeg stream indices were
    reordered after the override was created, resolve the entry by identity
    instead of blindly applying it to whatever track now owns the old index.
    Legacy overrides without an identity remain index-based for compatibility.
    """
    if audio_mode != "custom":
        return {}

    streams = list(audio_streams or [])
    stream_map = {int(stream.index): stream for stream in streams}
    custom_track_map: dict[int, dict[str, Any]] = {}
    for entry in list(override.get("audio_tracks", []) or []):
        if not isinstance(entry, dict):
            continue
        try:
            stored_index = int(entry.get("index"))
        except (TypeError, ValueError, OverflowError):
            continue
        resolved_index = stored_index
        identity = entry.get("source_identity")
        if isinstance(identity, dict) and identity and streams:
            current = stream_map.get(stored_index)
            if current is None or not _stream_matches_identity(current, identity):
                candidates = [
                    stream for stream in streams
                    if _stream_matches_identity(stream, identity)
                ]
                if len(candidates) != 1:
                    # Fail closed. Applying a custom codec/drop decision to the
                    # wrong language/track is worse than omitting an ambiguous
                    # stale override.
                    continue
                resolved_index = int(candidates[0].index)
        normalized = dict(entry)
        normalized["index"] = resolved_index
        custom_track_map[resolved_index] = normalized
    return custom_track_map


def _stream_matches_identity(stream: AudioStream, identity: dict[str, Any]) -> bool:
    expected_language = canonical_lang(str(identity.get("language") or ""))
    expected_codec = normalize_audio_codec(str(identity.get("codec") or ""))
    expected_channels = safe_int(identity.get("channels"), 0)
    expected_title = str(identity.get("title") or "").strip().casefold()

    if expected_language and canonical_lang(getattr(stream, "language", None)) != expected_language:
        return False
    if expected_codec and normalize_audio_codec(getattr(stream, "codec", "")) != expected_codec:
        return False
    if expected_channels > 0 and safe_int(getattr(stream, "channels", 0), 0) != expected_channels:
        return False
    if expected_title and str(getattr(stream, "title", None) or "").strip().casefold() != expected_title:
        return False
    return bool(expected_language or expected_codec or expected_channels > 0 or expected_title)


def select_streams_for_plan(
    audio_streams: list[AudioStream],
    rules: dict[str, Any],
    *,
    audio_mode: str,
    custom_track_map: dict[int, dict[str, Any]],
    apply_language_rules: bool,
    custom_tracks_declared: bool = False,
    output: Callable[[AudioStream], AudioOutput] | None = None,
    selection_notes: dict[int, str] | None = None,
    excluded_reasons: dict[int, str] | None = None,
) -> list[AudioStream]:
    """Select streams while preserving the precedence of custom track mapping."""
    if audio_mode == "custom" and (custom_track_map or custom_tracks_declared):
        stream_map = {int(stream.index): stream for stream in audio_streams}
        selected = [
            stream_map[index]
            for index in custom_track_map
            if index in stream_map and custom_track_map[index].get("mode") != "drop"
        ]
        if excluded_reasons is not None:
            kept = {stream.index for stream in selected}
            for index in stream_map.keys() - kept:
                excluded_reasons[index] = (
                    "Für diese Datei manuell abgewählt."
                    if custom_track_map.get(index, {}).get("mode") == "drop" else
                    "Im manuellen Spurplan für diese Datei nicht ausgewählt."
                )
        return selected
    if apply_language_rules:
        return choose_audio_streams(audio_streams, rules, output=output, selection_notes=selection_notes,
                                    excluded_reasons=excluded_reasons)
    return list(audio_streams)


def resolve_track_transcode(
    stream: AudioStream,
    rules: dict[str, Any],
    *,
    container: str,
    audio_mode: str,
    legacy_action: str,
    custom_entry: dict[str, Any] | None,
) -> tuple[bool, dict[str, Any], str]:
    """Resolve copy/transcode and raw target before processing filters are applied."""
    needs_transcode, target, reason = audio_transcode_decision(stream, rules)
    source_codec = normalize_audio_codec(stream.codec)
    container_forces_transcode = container == "mp4" and source_codec not in MP4_COMPATIBLE_AUDIO_CODECS
    container_reason = "Der MP4-Container unterstützt diesen Quellcodec für direktes Kopieren nicht."

    if container_forces_transcode:
        needs_transcode, target = _default_transcode(stream, rules)
        reason = container_reason

    if custom_entry and custom_entry.get("mode") == "custom":
        needs_transcode, target = _apply_custom_track_override(stream, custom_entry)
        reason = _manual_audio_reason(needs_transcode)
    elif audio_mode == "custom" and legacy_action in {"copy", "eac3", "aac"}:
        needs_transcode, target = _apply_legacy_action(
            stream,
            rules,
            legacy_action=legacy_action,
        )
        reason = _manual_audio_reason(needs_transcode)

    # Final, non-overridable MP4 guard. A custom "copy" cannot bypass it.
    if container_forces_transcode and not needs_transcode:
        needs_transcode, target = _default_transcode(stream, rules)
        reason = container_reason

    return needs_transcode, target, reason


def _manual_audio_reason(needs_transcode: bool) -> str:
    return (
        "Die Dateieinstellung verlangt eine Konvertierung."
        if needs_transcode else "Die Dateieinstellung verlangt direktes Kopieren."
    )


def _apply_custom_track_override(
    stream: AudioStream,
    custom_entry: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    forced_codec = str(custom_entry.get("codec") or "copy").lower()
    forced_bitrate = safe_int(custom_entry.get("bitrate"), 0) or safe_int(stream.bitrate, 0)
    if forced_codec == "copy":
        return False, {
            "codec": "copy",
            "channels": stream.channels,
            "bitrate": stream.bitrate,
        }
    return True, {
        "codec": forced_codec,
        "channels": stream.channels,
        "bitrate": forced_bitrate,
    }


def _apply_legacy_action(
    stream: AudioStream,
    rules: dict[str, Any],
    *,
    legacy_action: str,
) -> tuple[bool, dict[str, Any]]:
    if legacy_action == "copy":
        return False, {
            "codec": "copy",
            "channels": stream.channels,
            "bitrate": stream.bitrate,
        }
    if legacy_action == "eac3":
        _, target = _default_transcode(stream, rules)
        target["codec"] = "eac3"
        return True, target
    return True, (
        {"codec": "aac", "channels": 2, "bitrate": 256000}
        if safe_int(stream.channels, 0) >= 2
        else {"codec": "aac", "channels": 1, "bitrate": 128000}
    )


def default_target_for_stream(stream: AudioStream, rules: dict[str, Any]) -> dict[str, Any]:
    """Create the default transcode target for a stream."""
    return default_transcode_target(
        safe_int(stream.channels, 2),
        safe_int(stream.bitrate, 0),
        rules,
    )


def _default_transcode(
    stream: AudioStream,
    rules: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    return True, default_target_for_stream(stream, rules)
