"""Local history of completed general renames, stored once per batch."""
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
from uuid import uuid4

from .file_update_lock import file_update_lock
from .general_rename import RenameUndoEntry
from .json_io import atomic_write_json
from .path_defaults import app_documents_dir


_FORMAT = "DragonToolsGeneralRenameHistory"


@dataclass(frozen=True, slots=True)
class RenameBatch:
    key: str
    created: str
    entries: tuple[RenameUndoEntry, ...]


def _parse_undo_entry(data):
    original, renamed = Path(data["original"]), Path(data["renamed"])
    identity, directory = tuple(data["identity"]), tuple(data["directory_identity"])
    stamp = data.get("change_stamp")
    if (not original.is_absolute() or renamed.parent != original.parent or ".." in original.parts
            or original.name == renamed.name or len(identity) != 5 or len(directory) != 2 or not identity[1]
            or not all(type(value) is int for value in (*identity, *directory))
            or (stamp is not None and type(stamp) is not int)):
        raise ValueError("Ein Rücknahme-Eintrag hat ungültige Pfade oder Dateinachweise.")
    return RenameUndoEntry(original, renamed, identity, directory, stamp)


def _entry_data(entry):
    return {
        "original": str(entry.original), "renamed": str(entry.renamed),
        "identity": entry.identity, "directory_identity": entry.directory_identity,
        "change_stamp": entry.change_stamp,
    }


def _parse_batch(key, data):
    created, entries = data["created"], data["entries"]
    if not isinstance(created, str) or not isinstance(entries, list):
        raise ValueError("Der Umbenennungsverlauf enthält einen ungültigen Stapel.")
    return RenameBatch(key, created, tuple(map(_parse_undo_entry, entries)))


class RenameHistory:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else app_documents_dir() / "general_rename_history.json"

    def load(self) -> dict[str, RenameBatch]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        if (not isinstance(data, dict) or data.get("format") != _FORMAT or data.get("version") != 1
                or not isinstance(data.get("batches"), dict)):
            raise ValueError("Unbekanntes Format für den Umbenennungsverlauf.")
        try:
            return {key: _parse_batch(key, batch)
                    for key, batch in data["batches"].items()}
        except (KeyError, TypeError) as exc:
            raise ValueError("Der Umbenennungsverlauf enthält einen ungültigen Stapel.") from exc

    def _write(self, batches):
        atomic_write_json(self.path, {
            "format": _FORMAT, "version": 1,
            "batches": {key: {"created": batch.created, "entries": list(map(_entry_data, batch.entries))}
                        for key, batch in batches.items()},
        })

    def append(self, entries):
        entries = tuple(entries)
        if not entries:
            return
        batch = RenameBatch(uuid4().hex, datetime.now().isoformat(timespec="seconds"), entries)
        with file_update_lock(self.path, timeout_s=0.25):
            batches = self.load()
            batches[batch.key] = batch
            self._write(batches)

    def record_undo(self, batch, restored):
        restored = set(restored)
        if not restored:
            return
        with file_update_lock(self.path, timeout_s=0.25):
            batches = self.load()
            current = batches.get(batch.key)
            if current is None:
                return
            safe_entries = set(batch.entries)
            pending = tuple(entry for entry in current.entries
                            if entry not in safe_entries or entry.original not in restored)
            if pending:
                batches[batch.key] = RenameBatch(batch.key, current.created, pending)
            else:
                del batches[batch.key]
            self._write(batches)
