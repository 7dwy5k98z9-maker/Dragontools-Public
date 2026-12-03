"""Persist named substitutions with the regular settings-backup profiles."""
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .file_update_lock import file_update_lock
from .json_io import atomic_write_json
from .path_defaults import app_documents_dir


_FORMAT = "DragonToolsRenamePresets"
EPISODE_OFFSET_LIMIT = 9999


@dataclass(frozen=True, slots=True)
class RenamePreset:
    name: str
    search: str
    replacement: str
    regex: bool
    case_sensitive: bool
    episode_offset: int = 0

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 120:
            raise ValueError("Für einen Regelsatz sind 1 bis 120 Zeichen im Namen erforderlich.")
        if type(self.episode_offset) is not int or abs(self.episode_offset) > EPISODE_OFFSET_LIMIT:
            raise ValueError("Der Episodenversatz ist ungültig.")
        if (not isinstance(self.search, str) or not isinstance(self.replacement, str)
                or not (self.search or self.episode_offset)):
            raise ValueError("Der Regelsatz enthält kein gültiges Suchmuster oder keinen Ersatztext.")
        if type(self.regex) is not bool or type(self.case_sensitive) is not bool:
            raise ValueError("Ungültige Optionen für den Regelsatz.")


class RenamePresetStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else app_documents_dir() / "general_rename_profiles.json"

    def load(self) -> dict[str, RenamePreset]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        if (not isinstance(data, dict) or data.get("format") != _FORMAT or data.get("version") != 1
                or not isinstance(data.get("presets"), list)):
            raise ValueError("Unbekanntes Dateiformat für Umbenennungsregeln.")
        try:
            presets = [RenamePreset(**entry) for entry in data["presets"]]
        except TypeError as exc:
            raise ValueError("Ein Regelsatz enthält ungültige Einträge.") from exc
        by_name = {preset.name.casefold(): preset for preset in presets}
        if len(by_name) != len(presets):
            raise ValueError("Der Name eines Regelsatzes wird mehrfach verwendet.")
        return by_name

    def save(self, preset: RenamePreset, *, previous: RenamePreset | None = None) -> None:
        key = preset.name.casefold()
        with file_update_lock(self.path, timeout_s=0.25):
            presets = self.load()
            if presets.get(key) != previous:
                raise ValueError("Der Regelsatz wurde inzwischen geändert. Bitte erneut auswählen.")
            if previous == preset:
                return
            presets[key] = preset
            atomic_write_json(self.path, {
                "format": _FORMAT, "version": 1,
                "presets": [asdict(item) for item in presets.values()],
            })
