# -*- coding: utf-8 -*-
"""Transaktionale Dateisystem-Bausteine fuer Move-/Replace-Workflows.

Das Modul ist absichtlich Qt-unabhaengig. Destruktive Pfadoperationen sollen
hier zentral getestet werden koennen, ohne ``MoveThread`` oder eine GUI laden
zu muessen.
"""
from __future__ import annotations

import ctypes
import errno
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal
from copy import deepcopy
from functools import partial
from .move_copy_verification import verify_move_copy_size, verify_staged_path_copy
from .transaction_identity import (object_identity, same_object, move_path_receipt, path_receipt,
    receipt_identity_matches, receipt_matches, renamed_receipt_matches, receipts_match_after_rename)
from .windows_file_retry import retry_windows_file_operation


class PathTransactionRollbackError(OSError):
    """Commit schlug fehl und auch das automatische Rollback war nicht vollstaendig."""

    def __init__(self, operation_error: Exception, rollback_error: Exception, backup_path: Path):
        self.operation_error = operation_error
        self.rollback_error = rollback_error
        self.backup_path = Path(backup_path)
        super().__init__(
            "Transaktion fehlgeschlagen und Altbestand konnte nicht automatisch "
            f"wiederhergestellt werden. Backup bleibt unter {self.backup_path}: "
            f"Commit={operation_error}; Rollback={rollback_error}"
        )


def remove_path(path: str | Path) -> None:
    """Entfernt Datei, Symlink oder Verzeichnis ohne dem Suffix zu vertrauen."""
    target = Path(path)
    if target.is_symlink() or not target.is_dir():
        target.unlink(missing_ok=True)
    else:
        shutil.rmtree(target)


def unique_staging_path(destination: str | Path, *, attempts: int = 1000) -> Path:
    """Erzeugt einen kurzen, freien Staging-Pfad im selben Zielordner.

    Der temporaere Name darf den eigentlichen Zielnamen nicht verlaengern:
    Bereits gueltige lange Episodennamen koennen sonst das Komponentenlimit
    des Dateisystems/NAS ueberschreiten. Der Marker bleibt fuer Diagnose und
    Cleanup erhalten, der zufaellige Token verhindert Namenskollisionen.
    """
    dst = Path(destination)
    for _ in range(max(1, int(attempts))):
        token = uuid.uuid4().hex[:10]
        candidate = dst.with_name(f".__dragontools_partial__{token}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise RuntimeError(f"Kein freier Transaktionspfad gefunden fuer {dst.name}")




def publish_staged_no_replace(staging: str | Path, destination: str | Path) -> None:
    """Publish a fully staged sibling without overwriting a late destination.

    This is the commit primitive for moves that were planned against an absent
    destination.  A target that appears after conflict planning must never be
    silently replaced.  Windows ``os.rename`` already has no-replace semantics;
    Linux uses ``renameat2(RENAME_NOREPLACE)`` when available.  For regular files
    on other POSIX systems a hardlink provides the same atomic exclusion.
    """
    stage = Path(staging)
    dst = Path(destination)
    try:
        stage_stat = stage.lstat()
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Staging-Pfad fehlt: {stage}") from exc
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f"Move-Ziel wurde zwischenzeitlich belegt: {dst}")

    _publish_staged_on_platform(stage, dst, stage_stat)


def _publish_staged_on_platform(stage: Path, dst: Path, stage_stat: os.stat_result) -> None:
    if os.name == "nt":
        identity = (stage_stat.st_dev, stage_stat.st_ino)

        def recheck_staging():
            if not identity[1] or not same_object(stage, identity):
                raise OSError(f"Staging-Pfad wurde während der Übergabe ausgetauscht: {stage}")
            if dst.exists() or dst.is_symlink():
                raise FileExistsError(f"Move-Ziel wurde zwischenzeitlich belegt: {dst}")

        # Windows rename also rejects a target that appears during a retry.
        retry_windows_file_operation(lambda: os.rename(str(stage), str(dst)), before_retry=recheck_staging)
        return

    if os.name == "posix" and hasattr(ctypes, "CDLL"):
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            renameat2 = getattr(libc, "renameat2")
        except (OSError, AttributeError):
            renameat2 = None
        if renameat2 is not None:
            AT_FDCWD = -100
            RENAME_NOREPLACE = 1
            renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            renameat2.restype = ctypes.c_int
            rc = renameat2(
                AT_FDCWD, os.fsencode(stage), AT_FDCWD, os.fsencode(dst), RENAME_NOREPLACE
            )
            if rc == 0:
                return
            err = ctypes.get_errno()
            if err not in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}:
                if err == errno.EEXIST:
                    raise FileExistsError(err, os.strerror(err), str(dst))
                raise OSError(err, os.strerror(err), str(dst))

    # Portable POSIX fallback for files: hardlink creation is atomic and fails
    # with EEXIST instead of replacing a concurrently created target.
    if not stage.is_dir() or stage.is_symlink():
        os.link(str(stage), str(dst), follow_symlinks=False)
        remove_path(stage)
        return

    # Directory fallback for platforms without renameat2.  The project runtime
    # is Windows, where the branch above is atomic.  Keep the fallback fail-closed
    # for all ordinary late-conflict cases.
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f"Move-Ziel wurde zwischenzeitlich belegt: {dst}")
    os.rename(str(stage), str(dst))

def copy_file_to_staging(source, staging, *, follow_symlinks=False, checkpoint=None):
    src, stage = Path(source), Path(staging)
    if src.is_symlink() and not follow_symlinks:
        stage.symlink_to(os.readlink(src), target_is_directory=src.is_dir())
        return str(stage)
    identity = None
    try:
        with open(src, 'rb') as left, open(stage, 'xb') as right:
            identity = object_identity(stage)
            if checkpoint is None:
                shutil.copyfileobj(left, right, 1024 * 1024)
            else:
                checkpoint()
                while chunk := left.read(8 * 1024 * 1024):
                    right.write(chunk)
                    checkpoint()
            right.flush()
            os.fsync(right.fileno())
        shutil.copystat(src, stage, follow_symlinks=False)
        return str(stage)
    except Exception:
        # Exclusive creation owns only this inode; collisions never grant cleanup.
        if same_object(stage, identity):
            remove_path(stage)
        raise


def copy_path_to_staging(source: str | Path, staging: str | Path, *, checkpoint=None) -> None:
    """Kopiert Quelle vollstaendig in einen noch nicht existierenden Staging-Pfad."""
    src = Path(source)
    stage = Path(staging)
    copier = copy_file_to_staging if checkpoint is None else partial(copy_file_to_staging, checkpoint=checkpoint)
    if src.is_dir() and not src.is_symlink():
        stage.mkdir()
        identity = object_identity(stage)
        try:
            shutil.copytree(src, stage, copy_function=copier,
                symlinks=True, dirs_exist_ok=True)
        except Exception:
            if same_object(stage, identity):
                remove_path(stage)
            raise
    else:
        stage.parent.mkdir(parents=True, exist_ok=True)
        copier(src, stage, follow_symlinks=False)


@dataclass
class PathSwapTransaction:
    """Staged einen Pfad und ersetzt ein vorhandenes Ziel rollback-faehig.

    Ablauf:
      1. ``stage()`` kopiert die Quelle, ohne Quelle/Ziel zu veraendern.
      2. ``commit()`` benennt ein vorhandenes Ziel atomar auf ``backup_path`` um.
      3. Optionaler ``on_backup``-Callback kann diesen Zustand durable journalisieren.
      4. Staging wird atomar auf den Zielnamen committed.

    Schlaegt Schritt 3 oder 4 fehl, wird das Backup vor dem Weiterwerfen der
    Exception automatisch auf den Originalnamen zurueckgesetzt. Ein unerwarteter
    Callback-Fehler wird absichtlich nicht geschluckt: Rollback, dann Re-Raise.
    """

    source: Path
    destination: Path
    backup_path: Path
    staging_path: Path | None = None
    preserve_staging_on_rollback: bool = False
    backup_created: bool = False
    committed: bool = False
    replace_existing_destination: bool = True
    expected_destination_receipt: dict | None = None
    expected_staging_receipt: dict | None = None
    verification: Literal['content', 'size', 'metadata'] = 'content'

    def __post_init__(self) -> None:
        self.source = Path(self.source)
        self.destination = Path(self.destination)
        self.backup_path = Path(self.backup_path)
        if self.staging_path is not None:
            self.staging_path = Path(self.staging_path)
        self._destination_receipt = self._initial_receipt(self.destination, self.expected_destination_receipt)
        self._staging_receipt = self._initial_receipt(self.staging_path, self.expected_staging_receipt)
        self._backup_receipt = None
        self._source_receipt = None
        self.installed_receipt = None

    def _initial_receipt(self, path, expected):
        if expected is not None:
            return deepcopy(expected)
        if path is not None and (path.exists() or path.is_symlink()):
            return self._receipt(path)
        return None

    def _receipt(self, path, *, checkpoint=None):
        if self.verification == 'content':
            return path_receipt(path, checkpoint=checkpoint)
        return move_path_receipt(path, checkpoint=checkpoint, verify_size=self.verification == 'size')

    def _backup_matches_destination(self) -> bool:
        expected = self._destination_receipt
        if self._backup_receipt.get('verification') != expected.get('verification'):
            return renamed_receipt_matches(self.backup_path, expected)
        return (receipt_identity_matches(self.backup_path, self._backup_receipt)
                and receipts_match_after_rename(self._backup_receipt, expected))

    def stage(self, *, checkpoint=None) -> Path:
        if self.staging_path is None:
            self.staging_path = unique_staging_path(self.destination)
        if self.staging_path.exists() or self.staging_path.is_symlink():
            raise FileExistsError(f"Staging-Pfad existiert bereits: {self.staging_path}")
        source_receipt = self._receipt(self.source, checkpoint=checkpoint)
        self._source_receipt = source_receipt
        try:
            if checkpoint is None:
                copy_path_to_staging(self.source, self.staging_path)
            else:
                copy_path_to_staging(self.source, self.staging_path, checkpoint=checkpoint)
            self._staging_receipt = self._receipt(self.staging_path)
            if self.verification == 'size':
                verify_move_copy_size(source_receipt, self._staging_receipt, self.staging_path)
            elif self.verification == 'content':
                verify_staged_path_copy(self.source, self.staging_path, checkpoint=checkpoint)
            if not receipt_matches(self.source, source_receipt):
                raise OSError('Quelle wurde während des Kopierens ausgetauscht.')
        except (OSError, shutil.Error):
            self.cleanup_staging(best_effort=True)
            raise
        return self.staging_path

    def commit(
        self,
        *,
        on_backup: Callable[[Path, Path], None] | None = None,
    ) -> None:
        stage = self.staging_path
        if stage is None or not stage.exists():
            raise FileNotFoundError("Transaktions-Staging fehlt; stage() muss vor commit() erfolgreich sein.")
        if not receipt_matches(stage, self._staging_receipt):
            raise OSError('Transaktions-Staging wurde nach der Prüfung verändert.')

        if self.destination.exists() or self.destination.is_symlink():
            if not self.replace_existing_destination or not receipt_matches(self.destination, self._destination_receipt):
                raise FileExistsError(
                    f"Move-Ziel wurde zwischenzeitlich belegt: {self.destination}"
                )
            if self.backup_path.exists() or self.backup_path.is_symlink():
                raise FileExistsError(f"Backup-Pfad existiert bereits: {self.backup_path}")
            publish_staged_no_replace(self.destination, self.backup_path)
            self.backup_created = True

        try:
            if self.backup_created:
                self._backup_receipt = self._receipt(self.backup_path)
                if not self._backup_matches_destination():
                    # A same-path replace can return an edited regular file to its
                    # now vacant name if the rename moved the original object.
                    original_identity = self._destination_receipt['identity'][:2]
                    if not (self.preserve_staging_on_rollback
                            and original_identity[1]
                            and self.backup_path.is_file()
                            and not self.backup_path.is_symlink()
                            and self._backup_receipt['identity'][:2] == original_identity):
                        self._backup_receipt = None
                    raise OSError('Ziel wurde während der Backup-Übergabe verändert; Staging bleibt erhalten.')
                if on_backup is not None:
                    on_backup(self.destination, self.backup_path)
            publish_staged_no_replace(stage, self.destination)
            installed_receipt = self._receipt(self.destination)
            if not receipts_match_after_rename(installed_receipt, self._staging_receipt):
                if (same_object(self.destination, self._staging_receipt['identity'][:2])
                        and receipt_matches(self.source, self._source_receipt)):
                    remove_path(self.destination)
                raise OSError('Kopie wurde während der Ziel-Übergabe verändert.')
            self.committed = True
            self.staging_path = None
            self.installed_receipt = installed_receipt
        except Exception as operation_error:
            # Diese breite Grenze ist absichtlich: auch ein Programmier-/Callback-
            # Fehler nach dem Backup darf den Altbestand nicht unter falschem Namen
            # liegen lassen. Nach dem Rollback wird die Originalexception erneut
            # geworfen und damit nicht verschluckt.
            try:
                self.rollback()
            except (OSError, shutil.Error) as rollback_error:
                raise PathTransactionRollbackError(
                    operation_error,
                    rollback_error,
                    self.backup_path,
                ) from operation_error
            raise

    def rollback(self) -> None:
        """Stellt ein angelegtes Backup wieder her, sofern das Ziel noch frei ist.

        Bei caller-eigenem Staging (z. B. bereits vollständig erzeugter Output)
        kann ``preserve_staging_on_rollback`` gesetzt werden. Dann bleibt dieser
        Pfad bei einem fehlgeschlagenen Commit erhalten, während nur der
        Altbestand auf den Zielnamen zurückgerollt wird.
        """
        if not self.preserve_staging_on_rollback:
            self.cleanup_staging(best_effort=True)
        if not self.backup_created:
            return
        if not (self.backup_path.exists() or self.backup_path.is_symlink()):
            raise FileNotFoundError(f"Rollback nicht möglich: Backup fehlt: {self.backup_path}")
        if self.destination.exists() or self.destination.is_symlink():
            raise FileExistsError(
                f"Rollback nicht moeglich: Ziel existiert bereits: {self.destination}"
            )
        backup_matches = (
            renamed_receipt_matches(self.backup_path, self._destination_receipt)
            if self._backup_receipt is None
            else receipt_matches(self.backup_path, self._backup_receipt)
        )
        if not backup_matches:
            raise OSError('Transaktions-Backup wurde verändert; bleibt erhalten.')
        publish_staged_no_replace(self.backup_path, self.destination)
        self.backup_created = False

    def cleanup_staging(self, *, best_effort: bool = False) -> None:
        stage = self.staging_path
        if stage is None or not (stage.exists() or stage.is_symlink()):
            return
        if not renamed_receipt_matches(stage, self._staging_receipt):
            return
        try:
            remove_path(stage)
            self.staging_path = None
        except (OSError, shutil.Error):
            if not best_effort:
                raise

    def discard_backup(self) -> None:
        """Loescht den Altbestand erst nach erfolgreichem Commit."""
        if not self.backup_created:
            return
        if self.backup_path.exists() or self.backup_path.is_symlink():
            if not receipt_matches(self.backup_path, self._backup_receipt):
                raise OSError('Transaktions-Backup wurde verändert; bleibt erhalten.')
            remove_path(self.backup_path)
        self.backup_created = False
