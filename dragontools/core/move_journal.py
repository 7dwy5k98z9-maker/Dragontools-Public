# -*- coding: utf-8 -*-
"""Persistentes Journal für nicht abgeschlossene Verschiebevorgänge."""
from __future__ import annotations
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from .json_io import atomic_write_json as _atomic_write_json
from .path_syntax import path_compare_key
from .journal_runtime import recovery_may_run, register_journal
from .move_journal_utils import resume_companion_proofs
from .job_resume_selection import row_for_path
from .move_journal_contracts import MOVE_JOURNAL_VERSION, JOURNAL_FILE_PREFIX, ARCHIVE_DIR_NAME, TERMINAL_OK, MoveJournalWriteError
from .move_journal_storage import (move_journal_dir, active_move_journal_path, new_move_journal_path, list_move_journal_paths, read_move_journal_path, read_active_move_journals, read_active_move_journal, archive_move_journal_path, archive_active_move_journal)
from .move_journal_resume import build_move_resume_plan, format_unfinished_move_summary
from .move_journal_recovery import recover_interrupted_backups
from .move_journal_utils import (_remove_path, _normalize_status, _has_retryable_files, _json_safe_dict, _dedupe, _unique_archive_path, _now)

_LOG = logging.getLogger(__name__)

def recover_active_move_backups(
    root: str | Path | None = None, *, should_stop: Callable[[], bool] | None = None,
) -> dict[str, int]:
    totals = {
        "restored": 0,
        "kept": 0,
        "failed": 0,
        "completed": 0,
        "cleaned": 0,
        "ambiguous": 0,
    }
    for data in read_active_move_journals(root):
        # Finish each journal transaction before observing cancellation.
        if should_stop is not None and should_stop():
            break
        path_text = str(data.get("_journal_path") or "")
        if not path_text:
            continue
        path = Path(path_text)
        if not recovery_may_run(data, path):
            totals['kept'] += 1
            continue
        result = recover_interrupted_backups(data)
        for key in totals:
            totals[key] += int(result.get(key, 0) or 0)
        if any(
            int(result.get(key, 0) or 0)
            for key in ("restored", "failed", "completed", "cleaned", "ambiguous")
        ):
            try:
                _atomic_write_json(path, data)
            except OSError as exc:
                _LOG.warning("Move-Journal konnte nach Recovery nicht geschrieben werden: %s (%s)", path, exc)
                totals["failed"] += 1
                continue
        if data.get("active") and not _has_retryable_files(data):
            try:
                archive_move_journal_path(path, status="completed_after_crash")
            except OSError as exc:
                _LOG.warning("Abgeschlossenes Move-Journal konnte nicht archiviert werden: %s (%s)", path, exc)
                totals["failed"] += 1
    return totals

class MoveJournal:
    def __init__(
        self,
        path: str | Path | None = None,
        *,
        on_write_error: Callable[[str], None] | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else active_move_journal_path()
        self.data: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._on_write_error = on_write_error

    @classmethod
    def start(
        cls,
        *,
        files: list[str],
        target_paths: dict[str, str] | None = None,
        planned_targets: dict | None = None,
        sidecar_outputs_by_video: dict[str, list[str]] | None = None,
        conflict_mode: str = "skip",
        episode_replacement_mode: str = "auto",
        log_file: str | None = None,
        root: str | Path | None = None,
        on_write_error: Callable[[str], None] | None = None,
    ) -> "MoveJournal":
        journal = cls(new_move_journal_path(root), on_write_error=on_write_error)
        now = _now()
        restored_targets = _json_safe_dict(planned_targets or {})
        run_id = journal.path.stem.removeprefix(JOURNAL_FILE_PREFIX)
        journal.data = {
            "format": "DragonToolsMoveJournal",
            "format_version": MOVE_JOURNAL_VERSION,
            "active": True,
            "status": "running",
            "run_id": run_id,
            "started_at": now,
            "updated_at": now,
            "pid": os.getpid(),
            "log_file": str(log_file or ""),
            "conflict_mode": str(conflict_mode or "skip"),
            "episode_replacement_mode": str(episode_replacement_mode or "auto"),
            "target_paths": _json_safe_dict(target_paths or {}),
            "planned_targets": restored_targets,
            "sidecar_outputs_by_video": _json_safe_dict(sidecar_outputs_by_video or {}),
            "current_file": "",
            "files": {
                str(path): {
                    "status": "queued",
                    "target_dir": "",
                    "dest_path": "",
                    "message": "",
                    "phase": "queued",
                    "backup_pairs": [],
                    "companion_proofs": resume_companion_proofs(restored_targets.get(str(path))),
                    "cleanup_pending": False,
                    "cleanup_message": "",
                    "started_at": "",
                    "finished_at": "",
                }
                for path in files
            },
        }
        register_journal(journal.path)
        journal._write()
        return journal

    def update_planned_target_if_queued(self, source_path: str, target) -> bool:
        """Persist a changed target only while the file has not started moving."""
        with self._lock:
            row = self._row(source_path)
            if str(row.get("status") or "queued") != "queued":
                return False
            planned = self.data.setdefault("planned_targets", {})
            planned[str(source_path)] = _json_safe_dict({"value": target}).get("value")
            self._touch()
            return True

    def start_file(self, source_path: str, *, target_dir: str = "", dest_path: str = "") -> None:
        with self._lock:
            row = self._row(source_path)
            row["status"] = "running"
            row["phase"] = "video_pending"
            row["target_dir"] = str(target_dir or row.get("target_dir") or "")
            row["dest_path"] = str(dest_path or row.get("dest_path") or "")
            row["started_at"] = row.get("started_at") or _now()
            self.data["current_file"] = str(source_path)
            self._touch()

    def set_destination(self, source_path: str, *, target_dir: str, dest_path: str) -> None:
        with self._lock:
            row = self._row(source_path)
            target_dir, dest_path = str(target_dir or ""), str(dest_path or "")
            if row.get("target_dir") == target_dir and row.get("dest_path") == dest_path:
                return
            row["target_dir"] = target_dir
            row["dest_path"] = dest_path
            self._touch()

    def set_backups(self, source_path: str, pairs: list[dict[str, str]]) -> None:
        with self._lock:
            row = self._row(source_path)
            row["backup_pairs"] = [
                dict(p, original=str(p.get('original') or ''), backup=str(p.get('backup') or ''))
                for p in pairs
                if isinstance(p, dict)
            ]
            self._touch()

    def clear_backups(self, source_path: str) -> None:
        with self._lock:
            row = self._row(source_path)
            if row.get("backup_pairs"):
                row["backup_pairs"] = []
                self._touch()


    def set_cleanup_pending(self, source_path: str, *, message: str) -> None:
        with self._lock:
            row = self._row(source_path)
            row["cleanup_pending"] = True
            row["cleanup_message"] = str(message or "")
            row["status"] = "warn"
            row["message"] = str(message or "")
            self._touch()

    def set_commit_proof(self, source_path, source_receipt, destination_receipt):
        with self._lock:
            row = self._row(source_path)
            row['commit_proof'] = {'source': source_receipt, 'destination': destination_receipt}
            self._touch()

    def record_companion_proof(self, source_path, destination, source_receipt, destination_receipt):
        with self._lock:
            wanted = path_compare_key(str(source_path))
            by_video = self.data.get('sidecar_outputs_by_video') or {}
            for video, companions in by_video.items():
                if any(path_compare_key(str(path)) == wanted for path in companions or []):
                    row = row_for_path(self.data.get('files', {}), video)
                    if not row:
                        continue
                    row.setdefault('companion_proofs', {})[str(source_path)] = {
                        'destination': str(destination), 'source': source_receipt,
                        'receipt': destination_receipt}
                    self._touch()

    def companion_proof_for(self, source_path, destination):
        wanted = path_compare_key(str(source_path))
        with self._lock:
            for row in self.data.get('files', {}).values():
                proofs = row.get('companion_proofs', {}) if isinstance(row, dict) else {}
                for path, proof in proofs.items():
                    if (path_compare_key(path) == wanted
                            and path_compare_key(str(proof.get('destination'))) == path_compare_key(str(destination))):
                        return _json_safe_dict(proof)
        return None

    def clear_cleanup_pending(self, source_path: str) -> None:
        with self._lock:
            row = self._row(source_path)
            row["cleanup_pending"] = False
            row["cleanup_message"] = ""
            self._touch()

    def mark_video_committed(
        self,
        source_path: str,
        *,
        dest_path: str,
        message: str = "",
    ) -> None:
        """Persistiert den Video-Commit, bevor Companion-Dateien beginnen."""
        with self._lock:
            row = self._row(source_path)
            row["status"] = "running"
            row["phase"] = "sidecars_pending"
            if dest_path:
                row["dest_path"] = str(dest_path)
            row["message"] = str(message or "")
            self._touch()

    def finish_file(
        self,
        source_path: str,
        *,
        status: str,
        dest_path: str = "",
        message: str = "",
        phase: str | None = None,
    ) -> None:
        with self._lock:
            row = self._row(source_path)
            row["status"] = _normalize_status(status)
            if phase is not None:
                row["phase"] = str(phase or "")
            elif row["status"] in TERMINAL_OK:
                row["phase"] = "completed"
            if dest_path:
                row["dest_path"] = str(dest_path)
            row["message"] = str(message or "")
            row["finished_at"] = _now()
            if str(self.data.get("current_file") or "") == str(source_path):
                self.data["current_file"] = ""
            self._touch()

    def has_retryable_files(self) -> bool:
        return _has_retryable_files(self.data)

    def finish_run(self, *, status: str, keep_active: bool) -> None:
        with self._lock:
            if keep_active:
                self.data['status'] = str(status or 'incomplete')
                self.data['active'] = True
                self.data['finished_at'] = _now()
                self._touch()
                return
            # Keep the on-disk run visible until the archive is durable.
            self.data['status'] = str(status or 'completed')
            self.data['finished_at'] = _now()
            self._archive_completed()
            self.data['active'] = False

    def _row(self, source_path: str) -> dict[str, Any]:
        files = self.data.setdefault("files", {})
        wanted = path_compare_key(str(source_path))
        key = next((stored for stored in files if path_compare_key(stored) == wanted), str(source_path))
        return files.setdefault(
            key,
            {
                "status": "queued",
                "target_dir": "",
                "dest_path": "",
                "message": "",
                "phase": "queued",
                "backup_pairs": [],
                "cleanup_pending": False,
                "cleanup_message": "",
                "started_at": "",
                "finished_at": "",
            },
        )

    def _touch(self) -> None:
        self.data["updated_at"] = _now()
        self._write()

    def _write(self) -> None:
        try:
            _atomic_write_json(self.path, self.data)
        except (OSError, TypeError, ValueError) as exc:
            message = f"Move-Journal konnte nicht geschrieben werden: {self.path} ({exc})"
            _LOG.exception(message)
            if self._on_write_error:
                try:
                    self._on_write_error(message)
                except Exception as callback_exc:
                    _LOG.warning("Move-Journal-Fehlercallback fehlgeschlagen: %s", callback_exc)
            raise MoveJournalWriteError(message) from exc

    def _archive_completed(self) -> None:
        try:
            from .journal_archive import archive_journal
            archive = archive_journal(self.path, status=self.data.get('status', 'completed'),
                data=self.data, write=_atomic_write_json)
        except (OSError, TypeError, ValueError) as exc:
            message = f"Move-Journal konnte nicht archiviert werden: {self.path} ({exc})"
            _LOG.exception(message)
            if self._on_write_error:
                try:
                    self._on_write_error(message)
                except Exception as callback_exc:
                    _LOG.warning("Move-Journal-Fehlercallback fehlgeschlagen: %s", callback_exc)
            raise MoveJournalWriteError(message) from exc
