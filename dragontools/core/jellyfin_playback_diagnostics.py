"""Interpret the playback evidence reported by a live Jellyfin session."""
from dataclasses import dataclass

from .jellyfin_paths import path_key
from .media_library_path_mappings import map_local_to_external_path


@dataclass(frozen=True, slots=True)
class JellyfinPlayback:
    device: str
    title: str
    method: str
    reasons: tuple[str, ...]
    matches_file: bool


def _play_method(state, transcoding):
    raw = state.get("PlayMethod") or ""
    if raw == "DirectPlay":
        return "Direktwiedergabe"
    if transcoding.get("IsVideoDirect") is True:
        if transcoding.get("IsAudioDirect") is True:
            container = transcoding.get("Container")
            return f"Remux ({container})" if container else "Remux"
        return "Direct Stream (Audio angepasst)" if transcoding.get("IsAudioDirect") is False else "Direct Stream"
    if transcoding.get("IsVideoDirect") is False or raw == "Transcode":
        return "Transcoding"
    if raw == "DirectStream":
        return "Direct Stream"
    return "Wiedergabeart unbekannt"


def playback_diagnostics(sessions, file_path, mappings=()):
    keys = {path_key(file_path), path_key(map_local_to_external_path(file_path, mappings))} - {""}
    rows = []
    for session in sessions:
        item = session.get("NowPlayingItem")
        if not isinstance(item, dict):
            continue
        state = session.get("PlayState") or {}
        transcode = session.get("TranscodingInfo") or {}
        reason_values = transcode.get("TranscodeReasons") or ()
        reasons = tuple(value for value in reason_values if isinstance(value, str)) if isinstance(reason_values, (list, tuple)) else ()
        device = " · ".join(str(session[key]) for key in ("DeviceName", "Client", "ApplicationVersion") if session.get(key))
        title = " · ".join(str(item[key]) for key in ("SeriesName", "Name") if item.get(key))
        paths = {path_key(item.get("Path"))}
        paths.update(path_key(row.get("Path")) for row in (item.get("MediaSources") or [])
                     if isinstance(row, dict) and row.get("Id") == state.get("MediaSourceId"))
        rows.append(JellyfinPlayback(device or "Unbekannter Client", title or "Unbekannter Titel",
                                     _play_method(state, transcode), reasons, bool(paths & keys)))
    return sorted(rows, key=lambda row: not row.matches_file)
