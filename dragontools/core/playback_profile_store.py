"""Validate and persist locally defined device playback profiles."""
from dataclasses import asdict
import json
from pathlib import Path
from uuid import uuid4

from .device_playback import (
    PLAYBACK_HDR_FORMATS, PLAYBACK_PROFILES, PlaybackProfile, normalize_playback_container,
)
from .file_update_lock import file_update_lock
from .json_io import atomic_write_json
from .media_analyzer_subtitle_streams import _normalize_subtitle_codec
from .media_metadata import normalize_video_codec
from .path_defaults import app_documents_dir
from ..rules.audio_rule_basics import normalize_audio_codec


PROFILE_LIMITS = {
    "max_width": (1, 32768, "Breite"),
    "max_height": (1, 32768, "Höhe"),
    "max_depth": (1, 32, "Farbtiefe"),
    "max_channels": (0, 64, "Audiokanäle"),
    "max_fps": (0, 1000, "Bildrate"),
    "max_video_bitrate_kbps": (0, 10_000_000, "Video-Durchschnittsbitrate"),
}
_LIST_FIELDS = {
    "containers": ("Container", normalize_playback_container, True),
    "video_codecs": ("Videocodecs", lambda value: normalize_video_codec(value.replace(".", "")), True),
    "hdr_formats": ("Bildsignale", str, True),
    "audio_codecs": ("Audiocodecs", normalize_audio_codec, False),
    "subtitle_codecs": ("Untertitelcodecs", _normalize_subtitle_codec, False),
}
_BUILTIN_KEYS = {profile.key for profile in PLAYBACK_PROFILES}
_FORMAT = "DragonToolsPlaybackProfiles"


def _profile_pairs(raw, lists):
    pairs = set()
    for pair in _profile_list(raw, "Container/Codec-Paare", str, False):
        container, _, codec = pair.partition("/")
        container = normalize_playback_container(container.strip())
        codec = normalize_video_codec(codec.strip().replace(".", ""))
        if container not in lists["containers"] or codec not in lists["video_codecs"]:
            raise ValueError("Jedes Container/Codec-Paar muss in den gewählten Formatlisten vorkommen.")
        pairs.add((container, codec))
    return frozenset(pairs)


def _profile_list(raw, label, normalize, required) -> frozenset[str]:
    if not isinstance(raw, list) or not all(isinstance(value, str) for value in raw):
        raise ValueError(f"{label} als Liste von Formatnamen angeben.")
    values = frozenset(normalize(value.strip().lower()) for value in raw if value.strip())
    if required and not values:
        raise ValueError(f"Mindestens einen Eintrag für {label} angeben.")
    return values


def _profile_limit(raw, key):
    minimum, maximum, label = PROFILE_LIMITS[key]
    valid_types = (int, float) if key == "max_fps" else (int,)
    if type(raw) not in valid_types or not minimum <= raw <= maximum:
        raise ValueError(f"{label} muss zwischen {minimum} und {maximum} liegen.")
    return raw


def parse_playback_profile(data: dict, *, new: bool = False) -> PlaybackProfile:
    if not isinstance(data, dict):
        raise ValueError("Ein Geräteprofil muss ein JSON-Objekt sein.")
    key = f"custom_{uuid4().hex}" if new else data.get("key")
    if not isinstance(key, str) or not key.startswith("custom_") or len(key) <= len("custom_"):
        raise ValueError("Ungültige Kennung für ein eigenes Geräteprofil.")
    label = data.get("label")
    if not isinstance(label, str) or not label.strip():
        raise ValueError("Bitte einen Profilnamen eingeben.")
    lists = {name: _profile_list(data.get(name), *args) for name, args in _LIST_FIELDS.items()}
    limits = {name: _profile_limit(data.get(name), name) for name in PROFILE_LIMITS}
    if not lists["hdr_formats"].issubset(PLAYBACK_HDR_FORMATS):
        raise ValueError("Das Profil enthält ein unbekanntes Bildsignal.")
    if lists["audio_codecs"] and not limits["max_channels"]:
        raise ValueError("Für gewählte Audiocodecs mindestens einen Kanal zulassen.")
    pairs = _profile_pairs(data.get("container_codec_pairs", []), lists)
    return PlaybackProfile(key, label.strip(), **lists, **limits, container_codec_pairs=pairs)


def _serialize(profile: PlaybackProfile) -> dict:
    data = asdict(profile)
    for name in _LIST_FIELDS:
        data[name] = sorted(data[name])
    data["container_codec_pairs"] = [f"{container}/{codec}" for container, codec in sorted(profile.container_codec_pairs)]
    return data


def _validate_unique(profiles):
    keys = {profile.key for profile in profiles}
    labels = {profile.label.casefold() for profile in (*PLAYBACK_PROFILES, *profiles)}
    if len(keys) != len(profiles) or len(labels) != len(PLAYBACK_PROFILES) + len(profiles):
        raise ValueError("Der Name oder die Kennung eines Geräteprofils wird bereits verwendet.")


class PlaybackProfileStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else app_documents_dir() / "device_playback_profiles.json"

    def load(self) -> tuple[PlaybackProfile, ...]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return ()
        if not isinstance(data, dict) or data.get("format") != _FORMAT or data.get("version") != 1:
            raise ValueError("Unbekanntes Dateiformat für Geräteprofile.")
        if not isinstance(data.get("profiles"), list):
            raise ValueError("Die Liste der Geräteprofile fehlt.")
        profiles = tuple(parse_playback_profile(entry) for entry in data["profiles"])
        _validate_unique(profiles)
        return profiles

    def change(self, previous: PlaybackProfile | None, profile: PlaybackProfile | None) -> tuple[PlaybackProfile, ...]:
        """Apply a create, edit or delete without replacing newer edits to the same entry."""
        key = previous.key if previous is not None else profile.key
        if key in _BUILTIN_KEYS or (profile is not None and profile.key != key):
            raise ValueError("Ungültige Änderung am Geräteprofil.")
        with file_update_lock(self.path, timeout_s=1):
            profiles = {item.key: item for item in self.load()}
            if profiles.get(key) != previous:
                raise ValueError("Das Geräteprofil wurde inzwischen geändert. Bitte erneut auswählen.")
            if profile is None:
                del profiles[key]
            else:
                profiles[key] = parse_playback_profile(_serialize(profile))
            updated = tuple(profiles.values())
            _validate_unique(updated)
            atomic_write_json(self.path, {"format": _FORMAT, "version": 1,
                                         "profiles": [_serialize(item) for item in updated]})
        return updated
