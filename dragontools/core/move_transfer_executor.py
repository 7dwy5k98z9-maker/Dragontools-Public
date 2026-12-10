# -*- coding: utf-8 -*-
"""Low-level rollback-safe file and directory transfer executor."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable

from .move_journal import MoveJournalWriteError
from .move_phase_timing import measure_move_phase
from .move_transaction import (
    copy_path_to_staging, publish_staged_no_replace, remove_path, unique_staging_path,
)
from .move_copy_verification import verify_move_copy_size
from .transaction_identity import (move_path_receipt, object_identity, receipt_matches,
                                   renamed_receipt_matches, same_object, stat_identity)


class MoveTransferExecutor:
    def __init__(
        self,
        *,
        log: Callable[[str, str], None],
        wait: Callable[[], None],
        abort_immediately: Callable[[], bool],
        journal,
        conflicts,
    ) -> None:
        self.log = log
        self.wait = wait
        self.abort_immediately = abort_immediately
        self.journal = journal
        self.conflicts = conflicts

    def notify_progress(self, hook, amount: int) -> bool:
        if hook is None:
            return True
        try:
            hook(amount)
            return True
        except Exception as exc:
            self.log(
                f"⚠️ Fortschritts-Callback fehlgeschlagen; Dateitransaktion wird fortgesetzt: {exc}",
                "warn",
            )
            return False

    def move_file(
        self,
        src_p: Path,
        dst_p: Path,
        result: dict,
        backup_pairs: list[dict[str, str]],
        *,
        replacement_mode: str | None,
        hook=None,
        source_receipt=None,
        verify_copy_size: bool = True,
    ) -> bool:
        destination_installed = False
        tmp_p = None
        stage_identity = None
        installed_identity = None
        linked = False
        try:
            self.check_abort()
            verification = 'size' if verify_copy_size else 'metadata'
            if not source_receipt or source_receipt.get('verification') != verification:
                source_receipt = move_path_receipt(src_p, verify_size=verify_copy_size)
            linked = self._publish_hardlink_if_possible(src_p, dst_p, source_receipt)
            if linked:
                destination_installed = True
                installed_identity = source_receipt['identity'][:2]
                with measure_move_phase(self.log, src_p, "Prüfung der Dateiverknüpfung"):
                    self._verify_hardlink_commit(src_p, dst_p, source_receipt, verify_copy_size, hook)
            else:
                tmp_p = unique_staging_path(dst_p)
                with measure_move_phase(self.log, src_p, "Kopie"):
                    if source_receipt['kind'] == 'symlink':
                        copy_path_to_staging(src_p, tmp_p)
                        stage_identity = object_identity(tmp_p)
                    else:
                        progress_hook = hook
                        with open(src_p, 'rb') as fsrc, open(tmp_p, 'xb') as fdst:
                            stage_identity = object_identity(tmp_p)
                            self.check_abort()
                            while buf := fsrc.read(8 * 1024 * 1024):
                                fdst.write(buf)
                                if progress_hook is not None and not self.notify_progress(progress_hook, len(buf)):
                                    progress_hook = None
                                self.check_abort()
                            fdst.flush()
                            os.fsync(fdst.fileno())
                        shutil.copystat(src_p, tmp_p)
                self.check_abort()
                with measure_move_phase(self.log, src_p, "Kopie prüfen"):
                    stage_receipt = move_path_receipt(tmp_p, verify_size=verify_copy_size)
                    if verify_copy_size:
                        self._verify_copied_file(src_p, tmp_p, source_receipt, stage_receipt)
                self.journal.set_commit_proof(src_p, source_receipt, stage_receipt)
                self.check_abort()
                if not receipt_matches(tmp_p, stage_receipt) or not receipt_matches(src_p, source_receipt):
                    raise OSError('Quelle oder Staging wurde vor der Ziel-Übergabe verändert.')
                publish_staged_no_replace(tmp_p, dst_p)
                destination_installed = True
                if not receipt_matches(src_p, source_receipt):
                    raise OSError('Quelle wurde während der Ziel-Übergabe verändert.')
                installed_identity = stage_identity
                if not renamed_receipt_matches(dst_p, stage_receipt):
                    raise OSError('Kopie wurde während der Ziel-Übergabe verändert.')
            return self.finish_installed_file(src_p, dst_p, result, backup_pairs,
                replacement_mode=replacement_mode)
        except MoveJournalWriteError:
            # A persistence failure is fatal; never retry another transfer path.
            raise
        except (OSError, shutil.Error, InterruptedError) as exc:
            self.log(f'Verschieben: {exc}', 'warn' if isinstance(exc, InterruptedError) else 'error')
            if (destination_installed and same_object(dst_p, installed_identity)
                    and (not linked or same_object(src_p, installed_identity))):
                remove_path(dst_p)
                destination_installed = False
            result['ok'] = False
            return False
        finally:
            try:
                if tmp_p is not None and same_object(tmp_p, stage_identity):
                    remove_path(tmp_p)
            finally:
                if backup_pairs and not destination_installed:
                    self.conflicts.rollback(src_p, backup_pairs, result)

    def _publish_hardlink_if_possible(self, source, destination, source_receipt):
        if source_receipt['kind'] != 'file' or source_receipt['identity'][0] != destination.parent.stat().st_dev:
            return False
        # A hardlink can change ctime. Persist proof before either path is removed.
        self.journal.set_commit_proof(source, source_receipt, source_receipt)
        self.check_abort()
        try:
            os.link(str(source), str(destination))
        except OSError:
            return False
        return True

    def _verify_hardlink_commit(self, source, destination, source_receipt, verify_copy_size, hook):
        if not renamed_receipt_matches(source, source_receipt):
            raise OSError('Quelle oder Ziel wurde während des Hardlink-Commits verändert.')
        current = stat_identity(source, include_size=verify_copy_size)
        if hook is not None:
            self.notify_progress(hook, current[2] if verify_copy_size else source.stat().st_size)
        self.check_abort()
        if (stat_identity(source, include_size=verify_copy_size) != current
                or stat_identity(destination, include_size=verify_copy_size) != current):
            raise OSError('Quelle oder Ziel wurde vor dem Löschen verändert.')

    def _verify_copied_file(self, source, stage, source_receipt, stage_receipt):
        verify_move_copy_size(source_receipt, stage_receipt, stage)
        if not receipt_matches(source, source_receipt):
            raise OSError('Quelle wurde nach der Kopierprüfung verändert.')

    def check_abort(self):
        self.wait()
        if self.abort_immediately():
            raise InterruptedError('Verschieben sofort abgebrochen.')

    def finish_existing_file(self, source, destination, result, *, verify_copy_size=True):
        if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
            result['ok'] = True
            return True
        self.check_abort()
        source_receipt = move_path_receipt(source, verify_size=verify_copy_size)
        destination_receipt = move_path_receipt(destination, verify_size=verify_copy_size)
        if source_receipt != destination_receipt:
            raise OSError('Quelle und Ziel zeigen auf unterschiedliche Dateien.')
        self.journal.set_commit_proof(source, source_receipt, destination_receipt)
        completed = self.finish_installed_file(source, destination, result, [],
            replacement_mode=None, source_receipt=source_receipt,
            destination_receipt=destination_receipt)
        self.log(f'Datei liegt bereits im Zielordner: {destination.name}', 'info')
        return completed

    def move_directory(self, src_p: Path, dst_p: Path, result: dict, *, conflict_mode: str,
                       verify_copy_size: bool = True) -> bool:
        from .move_directory_transfer import move_directory
        return move_directory(self, src_p, dst_p, result, conflict_mode, verify_copy_size=verify_copy_size)

    @staticmethod
    def resolve_directory_rename_path(dst_p: Path) -> Path:
        for idx in range(1, 1000):
            candidate = dst_p.parent / f"{dst_p.name}_{idx:02d}"
            if not candidate.exists():
                return candidate
        raise RuntimeError(f"Kein freier Ordnername gefunden für {dst_p.name}")

    def finish_installed_file(
        self,
        src_p: Path,
        dst_p: Path,
        result: dict,
        backup_pairs: list[dict[str, str]],
        *,
        replacement_mode: str | None,
        source_receipt=None,
        destination_receipt=None,
    ) -> bool:
        if source_receipt is not None and not receipt_matches(src_p, source_receipt):
            raise OSError('Quelle wurde vor dem Löschen verändert.')
        if destination_receipt is not None and not receipt_matches(dst_p, destination_receipt):
            raise OSError('Installiertes Ziel wurde vor dem Cleanup verändert.')
        result["ok"] = True
        result["dest_path"] = str(dst_p)
        video_conflict_count = len(result.get("conflict_paths") or [])
        artifact_count = len(result.get("replacement_artifact_paths") or [])
        if replacement_mode == "delete_first":
            result["deleted_existing"] = bool(video_conflict_count)
            result["deleted_existing_count"] = video_conflict_count
        elif replacement_mode == "overwrite":
            result["replaced_existing"] = bool(video_conflict_count)
            result["replaced_existing_count"] = video_conflict_count
        if replacement_mode in {"delete_first", "overwrite"}:
            result["replacement_artifacts_removed_count"] = artifact_count
        try:
            src_key = os.path.normcase(os.path.abspath(str(src_p)))
            dst_key = os.path.normcase(os.path.abspath(str(dst_p)))
            if src_p.exists() and src_key != dst_key:
                src_p.unlink()
        except OSError as exc:
            message = f"Zieldatei installiert; Quelldatei konnte nicht gelöscht werden: {exc}"
            result["cleanup_pending"] = True
            result["cleanup_message"] = message
            self.journal.set_cleanup_pending(src_p, message)
            self.log(f"⚠️ {message}", "warn")
        if not result.get('cleanup_pending'):
            self.conflicts.discard(src_p, backup_pairs, result)
        return True

    def remove_committed_source(self, src_p: Path) -> bool:
        try:
            if src_p.exists() or src_p.is_symlink():
                remove_path(src_p)
            return True
        except (OSError, shutil.Error) as exc:
            self.log(f"⚠️ Ziel ist vollständig vorhanden, Quelle konnte aber nicht entfernt werden: {exc}", "warn")
            return False
