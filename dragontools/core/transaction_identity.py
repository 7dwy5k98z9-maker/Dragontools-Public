"""Filesystem receipts binding destructive actions to the objects they verified."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from .conversion_job_report import record_content_read


def stat_identity(path, *, include_size=True):
    return _stat_identity(Path(path).lstat(), include_size=include_size)


def _stat_identity(info, *, include_size=True):
    return [info.st_dev, info.st_ino, info.st_size if include_size else None,
            info.st_mtime_ns, info.st_ctime_ns]


def receipt_identity_matches(path, receipt):
    try:
        return (isinstance(receipt, dict)
                and stat_identity(path, include_size=receipt.get('verification') != 'metadata')
                == receipt.get('identity'))
    except OSError:
        return False


def object_identity(path):
    """Device/inode stays stable across our own rename and metadata updates."""
    return stat_identity(path)[:2]


def same_object(path, identity):
    try:
        return identity is not None and object_identity(path) == list(identity)
    except OSError:
        return False


def _content_digest(path, checkpoint=None):
    if checkpoint is not None:
        checkpoint()
    path = Path(path)
    before = stat_identity(path)
    digest = hashlib.sha256()
    if path.is_symlink():
        digest.update(b'link\0' + os.fsencode(os.readlink(path)))
    elif path.is_dir():
        digest.update(b'directory\0')
        for child in sorted(path.iterdir(), key=lambda p: p.name):
            digest.update(json.dumps(child.name, ensure_ascii=True).encode('ascii'))
            digest.update(_content_digest(child, checkpoint).encode('ascii'))
    else:
        digest.update(b'file\0')
        bytes_read = 0
        with path.open('rb') as handle:
            while chunk := handle.read(8 * 1024 * 1024):
                digest.update(chunk)
                bytes_read += len(chunk)
                if checkpoint is not None:
                    checkpoint()
        record_content_read(bytes_read)
    if stat_identity(path) != before:
        raise OSError(f'Pfad wurde während der Prüfung verändert: {path}')
    return digest.hexdigest()


def path_receipt(path, *, checkpoint=None):
    """Full content, tree shape and stable stat identity, stored in JSON journals."""
    before = stat_identity(path)
    digest = _content_digest(path) if checkpoint is None else _content_digest(path, checkpoint)
    if stat_identity(path) != before:
        raise OSError(f'Pfad wurde während der Prüfung verändert: {path}')
    receipt = {'identity': before, 'content': digest}
    if Path(path).is_dir() and not Path(path).is_symlink():
        receipt['members'] = _member_identities(Path(path))
    return receipt


def move_path_receipt(path, *, checkpoint=None, verify_size=True, include_members=None):
    """Snapshot a path for an in-flight move or journal recovery."""
    if checkpoint is not None:
        checkpoint()
    path = Path(path)
    info = path.lstat()
    if include_members is None:
        include_members = verify_size
    receipt = {'verification': 'size' if verify_size else 'metadata',
               'identity': _stat_identity(info, include_size=verify_size)}
    if stat.S_ISLNK(info.st_mode):
        receipt['kind'] = 'symlink'
        receipt['target'] = os.readlink(path)
    elif stat.S_ISDIR(info.st_mode):
        receipt['kind'] = 'directory'
        if include_members:
            receipt['members'] = [
                [child.name, move_path_receipt(child, checkpoint=checkpoint,
                                               verify_size=verify_size, include_members=True)]
                for child in sorted(path.iterdir(), key=lambda item: item.name)
            ]
    elif stat.S_ISREG(info.st_mode):
        receipt['kind'] = 'file'
    else:
        raise OSError(f'Verschieben wird für diesen Dateityp nicht unterstützt: {path}')
    if receipt['kind'] != 'file' and not receipt_identity_matches(path, receipt):
        raise OSError(f'Pfad wurde während der Prüfung verändert: {path}')
    return receipt


def _current_receipt(path, expected):
    verification = expected.get('verification')
    if verification in ('size', 'metadata'):
        return move_path_receipt(path, verify_size=verification == 'size', include_members='members' in expected)
    return path_receipt(path)


def _member_identities(root):
    rows = []
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        rows.append([child.name, stat_identity(child)])
        if child.is_dir() and not child.is_symlink():
            rows.append([child.name, _member_identities(child)])
    return rows


def _is_receipt(receipt):
    return (isinstance(receipt, dict) and bool(receipt.get('identity'))
            and (receipt.get('verification') in ('size', 'metadata') or bool(receipt.get('content'))))


def receipt_matches(path, receipt):
    if not _is_receipt(receipt):
        return False
    try:
        return _current_receipt(path, receipt) == receipt
    except (OSError, ValueError):
        return False


def renamed_receipt_matches(path, receipt):
    """A known rename can change the root ctime."""
    if not _is_receipt(receipt):
        return False
    try:
        current = _current_receipt(path, receipt)
        return receipts_match_after_rename(current, receipt)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def receipts_match_after_rename(current, expected):
    """Compare two captured receipts while allowing a rename to change ctime."""
    return (_is_receipt(current) and _is_receipt(expected)
            and current == dict(expected, identity=expected['identity'][:4] + current['identity'][4:]))


def validate_destination_name(name):
    if name is None:
        return
    text = str(name)
    if (not text or text in {'.', '..'} or any(c in text for c in '/\\:')
            or any(ord(c) < 32 for c in text)):
        raise ValueError('Move-Zielname muss ein einzelner Dateiname sein.')
