"""Preview and apply filename changes to an explicit list of files."""
from __future__ import annotations

import os
import re
import stat
from collections import Counter, deque
from dataclasses import dataclass, replace
from pathlib import Path

from .move_transaction import publish_staged_no_replace
from .path_syntax import to_long_path
from .transaction_identity import local_change_stamp
from .windows_file_retry import retry_windows_file_operation


_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE_NAME = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class RenameUndoEntry:
    original: Path
    renamed: Path
    identity: tuple[int, ...]
    directory_identity: tuple[int, int]
    change_stamp: int | None = None


@dataclass(frozen=True, slots=True)
class RenameRow:
    source: Path
    target: Path | None = None
    status: str = "pending"
    detail: str = ""
    source_identity: tuple[int, ...] = ()
    directory_identity: tuple[int, int] = ()
    change_stamp: int | None = None
    undo_entry: RenameUndoEntry | None = None
    apply_order: int = 0


def _validate_target_name(name: str) -> None:
    if _INVALID_NAME.search(name) or name.endswith((".", " ")):
        raise ValueError("Der Zielname enthält ein unzulässiges Zeichen oder endet mit Punkt oder Leerzeichen.")
    if _DEVICE_NAME.fullmatch(name.split(".", 1)[0].rstrip(" ")):
        raise ValueError("Der Zielname ist unter Windows reserviert.")
    if len(name.encode("utf-16-le", errors="surrogatepass")) > 510:
        raise ValueError("Der Zielname überschreitet 255 Zeichen nach Windows-Zählung.")


def _directory_identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino


def _filesystem_path(path: Path) -> Path:
    if os.name == "nt" and len(str(path).encode("utf-16-le", errors="surrogatepass")) >= 480:
        return Path(to_long_path(path))
    return path


def _regular_identity(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Die Auswahl muss auf eine reguläre Datei zeigen.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _check_destination(source: Path, target: Path, identity: tuple[int, ...]) -> None:
    try:
        target.lstat()
    except FileNotFoundError:
        return
    if _spelling_only(source, target) and _regular_identity(target) == identity:
        return
    raise FileExistsError("Der Zielname ist bereits belegt.")


def _spelling_only(source: Path, target: Path) -> bool:
    return os.name == "nt" and os.path.normcase(source.name) == os.path.normcase(target.name)


def _preview_destination(row, source, target, *, allow_chain):
    try:
        _check_destination(source, target, row.source_identity)
    except FileExistsError as exc:
        return replace(row, status="needs_target" if allow_chain else "conflict", detail=str(exc))
    return row


def _preview_file(source: Path, substitute, directories: dict, *, allow_chain) -> RenameRow:
    target = None
    try:
        stem, matches = substitute(source.stem)
        if not matches:
            return RenameRow(source, status="unmatched")
        if not stem or stem in {".", ".."}:
            raise ValueError("Der neue Name vor der Dateiendung ist leer oder ungültig.")
        name = stem + source.suffix
        if name == source.name:
            return RenameRow(source, status="same")
        _validate_target_name(name)
        target = source.with_name(name)
        parent = source.parent
        if parent not in directories:
            directories[parent] = _directory_identity(_filesystem_path(parent))
        filesystem_source, filesystem_target = _filesystem_path(source), _filesystem_path(target)
        identity = _regular_identity(filesystem_source)
        row = RenameRow(source, target, "ready", source_identity=identity, directory_identity=directories[parent])
        return _preview_destination(row, filesystem_source, filesystem_target, allow_chain=allow_chain)
    except (OSError, ValueError) as exc:
        return RenameRow(source, target, "invalid", str(exc))


def _location_key(path, directory):
    if not directory[1]:
        directory = os.path.normcase(str(path.parent))
    return directory, os.path.normcase(path.name)


def _resolve_preview_order(rows):
    candidates = ("ready", "needs_target")
    keys = {index: _location_key(row.target, row.directory_identity)
            for index, row in enumerate(rows) if row.status in candidates}
    targets = Counter(keys.values())
    available = deque()
    waiting = {}
    for index, key in keys.items():
        row = rows[index]
        if targets[key] > 1:
            rows[index] = replace(row, status="conflict", detail="Mehrere Dateien haben denselben Zielnamen.")
        elif row.status == "ready":
            available.append(index)
        else:
            waiting[key] = index

    # A move frees its source name for the next row in the chain.
    while available:
        row = rows[available.popleft()]
        follower = waiting.pop(_location_key(row.source, row.directory_identity), None)
        if follower is not None:
            rows[follower] = replace(rows[follower], status="ready", detail="", apply_order=row.apply_order + 1)
            available.append(follower)
    for index in waiting.values():
        rows[index] = replace(rows[index], status="conflict")
    return rows


def preview_general_rename(sources, substitute, *, should_stop, allow_chain=False) -> list[RenameRow] | None:
    directories = {}
    rows = []
    for source in sources:
        if should_stop():
            return None
        rows.append(_preview_file(source, substitute, directories, allow_chain=allow_chain))
    return _resolve_preview_order(rows)


def _change_stamp(path, identity):
    return local_change_stamp(path, {"kind": "file", "identity": list(identity)})


def _recheck_source(row, source):
    if _directory_identity(source.parent) != row.directory_identity:
        raise OSError("Der Quellordner wurde seit der Vorschau ausgetauscht.")
    if _regular_identity(source) != row.source_identity:
        raise OSError("Die Quelldatei wurde seit der Vorschau verändert.")
    if row.change_stamp is not None and _change_stamp(source, row.source_identity) != row.change_stamp:
        raise OSError("Die Quelldatei wurde seit der Umbenennung verändert.")


def preview_undo_rename(entries, *, should_stop):
    rows = []
    for entry in entries:
        if should_stop():
            return None
        row = RenameRow(entry.renamed, entry.original, "ready", source_identity=entry.identity,
                        directory_identity=entry.directory_identity, change_stamp=entry.change_stamp)
        try:
            _validate_target_name(entry.original.name)
            source, target = _filesystem_path(row.source), _filesystem_path(row.target)
            _recheck_source(row, source)
            row = _preview_destination(row, source, target, allow_chain=True)
        except (OSError, ValueError) as exc:
            row = replace(row, status="invalid", detail=str(exc))
        rows.append(row)
    return _resolve_preview_order(rows)


def apply_general_rename(row: RenameRow, *, capture_undo=False) -> RenameRow:
    if row.status != "ready" or row.target is None:
        return row
    source, target = _filesystem_path(row.source), _filesystem_path(row.target)
    spelling_only = _spelling_only(source, target)

    def recheck():
        _recheck_source(row, source)
        if spelling_only:
            _check_destination(source, target, row.source_identity)

    try:
        recheck()
        if spelling_only:
            retry_windows_file_operation(lambda: os.rename(source, target), before_retry=recheck)
        else:
            publish_staged_no_replace(source, target)
    except (OSError, ValueError) as exc:
        return replace(row, status="failed", detail=str(exc))
    detail = f"Vorher: {source.name}"
    entry = None
    if capture_undo:
        try:
            identity = _regular_identity(target)
            if identity[1] and identity[:4] == row.source_identity[:4]:
                entry = RenameUndoEntry(row.source, row.target, identity, row.directory_identity,
                                        _change_stamp(target, identity))
        except (OSError, ValueError):
            pass
        if entry is None:
            detail += " · Identität für Rücknahme konnte nicht bestätigt werden."
    return RenameRow(row.target, status="done", detail=detail, undo_entry=entry)
