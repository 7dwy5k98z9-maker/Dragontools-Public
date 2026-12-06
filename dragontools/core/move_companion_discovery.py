# -*- coding: utf-8 -*-
"""Discovery of existing companion files for Move-Only and Renamer jobs.

The conversion pipeline already knows generated companions via its artifact
registry.  Move-Only starts from arbitrary existing media, so those companions
must be discovered from the source directory before MoveThread starts.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import os
from pathlib import Path

from .path_syntax import VIDEO_EXTENSIONS, path_compare_key
from .transaction_identity import stat_identity

_SUBTITLE_EXTENSIONS = frozenset({".srt", ".ass", ".ssa", ".sup", ".sub", ".idx", ".vtt"})
_CHAPTER_SUFFIXES = (".chapters.xml", ".chapter.xml", "-chapters.xml", "_chapters.xml")


def _file_stems(name: str):
    if name.endswith(".nfo"):
        yield name[:-4]
        return
    for suffix in _CHAPTER_SUFFIXES:
        if name.endswith(suffix):
            yield name[:-len(suffix)]
            return
    stem, dot, extension = name.rpartition(".")
    if dot and f".{extension}" in _SUBTITLE_EXTENSIONS:
        while stem:
            yield stem
            stem = stem.rpartition(".")[0]


def _scan_companions(folder: Path) -> dict[str, list[str]]:
    by_stem = defaultdict(list)
    with os.scandir(folder) as entries:
        for entry in entries:
            name = entry.name.casefold()
            if name.endswith(".trickplay") and entry.is_dir():
                by_stem[name.removesuffix(".trickplay")].append(entry.name)
                continue
            stems = tuple(_file_stems(name))
            if stems and entry.is_file():
                for stem in stems:
                    by_stem[stem].append(entry.name)
    return by_stem


def discover_move_companions(video_path: str | Path) -> list[str]:
    """Return same-folder companions of any type with the video's name.

    Dots, underscores and hyphens separate subtitle qualifiers, chapter and
    artwork suffixes. Other videos and companions belonging to a more specific
    neighbouring video are excluded. The renamer keeps its own narrower index.
    """
    video = Path(video_path)
    try:
        with os.scandir(video.parent) as entries:
            candidates = [
                (entry.name, entry.is_file(follow_symlinks=False))
                for entry in entries
                if entry.is_file(follow_symlinks=False) or entry.is_dir(follow_symlinks=False)
            ]
    except OSError:
        return []
    video_stems = {
        Path(name).stem.casefold() for name, is_file in candidates
        if is_file and Path(name).suffix.casefold() in VIDEO_EXTENSIONS
    }
    stem = video.stem.casefold()
    names = []
    for name, is_file in candidates:
        folded = name.casefold()
        if is_file and Path(name).suffix.casefold() in VIDEO_EXTENSIONS:
            continue
        if not (is_file and folded == stem) and not any(
            folded.startswith(stem + separator) for separator in (".", "_", "-")
        ):
            continue
        if any(len(other) > len(stem) and any(folded.startswith(other + separator)
                for separator in (".", "_", "-")) for other in video_stems):
            continue
        names.append(name)
    return [str(video.parent / name) for name in sorted(names, key=str.casefold)]


def prepare_move_only_source(video_path: str) -> list[str]:
    video = Path(video_path)
    if not video.is_file():
        raise FileNotFoundError(f"Quelldatei zum Verschieben nicht gefunden: {video.name}")
    return discover_move_companions(video)


@dataclass
class _RenameFolderSnapshot:
    directory_identity: tuple[int, int]
    by_stem: dict[str, list[str]]
    identities: dict[str, list[int] | None]
    consumed: set[str] = field(default_factory=set)


def _directory_identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino


class RenameCompanionIndex:
    """Snapshot each source folder once for a single rename batch."""

    def __init__(self) -> None:
        self._folders: dict[str, _RenameFolderSnapshot] = {}

    def for_video(self, video: Path) -> dict[Path, list[int] | None]:
        folder = video.parent
        folder_key = path_compare_key(folder.absolute())
        identity = _directory_identity(folder)
        snapshot = self._folders.get(folder_key)
        if snapshot is None:
            by_stem = _scan_companions(folder)
            names = {name for matches in by_stem.values() for name in matches}
            identities = {}
            for name in names:
                try:
                    identities[name] = stat_identity(folder / name)
                except OSError:
                    identities[name] = None
            if _directory_identity(folder) != identity:
                raise OSError(f"Quellordner wurde während der Begleitdateisuche ausgetauscht: {folder}")
            snapshot = _RenameFolderSnapshot(identity, by_stem, identities)
            self._folders[folder_key] = snapshot
        elif snapshot.directory_identity != identity:
            raise OSError(f"Quellordner wurde seit der Begleitdateisuche ausgetauscht: {folder}")

        names = sorted(snapshot.by_stem.get(video.stem.casefold(), ()), key=str.casefold)
        return {folder / name: snapshot.identities[name] for name in names if name not in snapshot.consumed}

    def consume(self, companions: list[Path]) -> None:
        for path in companions:
            self._folders[path_compare_key(path.parent.absolute())].consumed.add(path.name)


def merge_discovered_move_companions(
    files: list[str] | tuple[str, ...],
    existing: dict[str, list[str]] | None = None,
) -> dict[str, list[str]]:
    """Merge discovered source companions with an existing companion map."""
    result = {str(key): list(values or []) for key, values in (existing or {}).items()}
    for file_path in files:
        key = str(file_path)
        merged = list(result.get(key, []))
        seen = {str(Path(value).absolute()).casefold() for value in merged}
        for companion in discover_move_companions(key):
            normalized = str(Path(companion).absolute()).casefold()
            if normalized not in seen:
                merged.append(companion)
                seen.add(normalized)
        if merged:
            result[key] = merged
    return result


__all__ = ["RenameCompanionIndex", "discover_move_companions", "merge_discovered_move_companions"]
