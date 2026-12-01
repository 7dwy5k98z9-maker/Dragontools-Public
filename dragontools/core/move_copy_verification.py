# -*- coding: utf-8 -*-
"""Bounded-memory full-content checks for destructive cross-volume moves."""
from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass
import hashlib
import os
from .transaction_identity import stat_identity

_SAMPLE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class VerifiedFileCopy:
    source_receipt: dict
    staged_receipt: dict


def verify_move_copy_size(source_receipt: dict, copied_receipt: dict, path: Path) -> None:
    """Verify every copied file's byte count and the shape of a copied tree."""
    kind = source_receipt['kind']
    if kind != copied_receipt['kind']:
        raise OSError(f'Dateityp der Kopie stimmt nicht überein: {path}')
    if kind == 'file':
        expected_bytes = source_receipt['identity'][2]
        copied_bytes = copied_receipt['identity'][2]
        if expected_bytes != copied_bytes:
            raise OSError(f'Größenprüfung fehlgeschlagen: {path} ({copied_bytes} statt {expected_bytes} Byte)')
    elif kind == 'symlink':
        if source_receipt['target'] != copied_receipt['target']:
            raise OSError(f'Symlink-Ziel der Kopie stimmt nicht überein: {path}')
    else:
        source_members = dict(source_receipt['members'])
        copied_members = dict(copied_receipt['members'])
        if source_members.keys() != copied_members.keys():
            raise OSError(f'Ordner-Kopie ist unvollständig: {path}')
        for name, member in source_members.items():
            verify_move_copy_size(member, copied_members[name], path / name)


def verify_staged_path_copy(source: Path, staged: Path, *, checkpoint=None) -> None:
    """Verify directory contents and symlink targets without following links."""
    if checkpoint is not None:
        checkpoint()
    if source.is_symlink():
        if not staged.is_symlink() or os.readlink(source) != os.readlink(staged):
            raise OSError(f"Symlink-Kopie stimmt nicht überein: {source}")
    elif source.is_dir():
        if staged.is_symlink() or not staged.is_dir():
            raise OSError(f"Ordner-Kopie fehlt: {staged}")
        originals = {p.name: p for p in source.iterdir()}
        copies = {p.name: p for p in staged.iterdir()}
        if originals.keys() != copies.keys():
            raise OSError(f"Ordner-Kopie ist unvollständig: {staged}")
        for name, path in originals.items():
            verify_staged_path_copy(path, copies[name], checkpoint=checkpoint)
    else:
        if staged.is_symlink():
            raise OSError(f"Unerwarteter Symlink in Kopie: {staged}")
        verify_staged_file_copy(source, staged, checkpoint=checkpoint)


def verify_staged_file_copy(source: str | Path, staged: str | Path, *, checkpoint=None) -> VerifiedFileCopy | None:
    """Compare every byte before source deletion, with bounded memory."""
    src = Path(source)
    dst = Path(staged)
    source_before = stat_identity(src)
    staged_before = stat_identity(dst)
    source_size = source_before[2]
    staged_size = dst.stat().st_size
    if staged_size != source_size:
        raise OSError(
            f"Größenprüfung fehlgeschlagen: Quelle={source_size} Byte, Kopie={staged_size} Byte"
        )
    offset = 0
    digest = hashlib.sha256(b'file\0')
    with src.open('rb') as left, dst.open('rb') as right:
        while True:
            if checkpoint is not None:
                checkpoint()
            chunk = left.read(_SAMPLE_BYTES)
            if chunk != right.read(_SAMPLE_BYTES):
                raise OSError(f"Integritätsprüfung der Kopie fehlgeschlagen (Byte-Offset {offset}).")
            if not chunk:
                break
            digest.update(chunk)
            offset += len(chunk)
    if (offset != source_size or stat_identity(src) != source_before
            or stat_identity(dst) != staged_before):
        raise OSError("Quelle wurde während der Integritätsprüfung verändert.")
    if src.is_symlink() or dst.is_symlink():
        return None
    content = digest.hexdigest()
    return VerifiedFileCopy(
        {'identity': source_before, 'content': content},
        {'identity': staged_before, 'content': content},
    )
