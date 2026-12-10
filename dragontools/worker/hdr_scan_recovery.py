"""Recover a completed HDR10+ scan after a failed stream-copy remux."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from shutil import which

from ..core.file_update_lock import file_update_lock
from ..core.hdr10plus_generation import validate_hdr10plus_json_payload
from ..core.json_io import atomic_write_json
from ..core.path_defaults import app_documents_dir
from ..core.transaction_identity import path_receipt, receipt_matches, stat_identity
from .verification_control import require_running, stopped


def _json_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


class HDRScanRecovery:
    def __init__(self, source, receipt, stream_index, extractor, *, worker, log):
        self.source = source
        self.receipt = receipt
        self.stream_index = stream_index
        self.extractor = extractor
        self.worker = worker
        self.log = log
        self.version = ""
        self._loaded = None

    def prepare(self, metadata, frames, options):
        self.metadata, self.frames, self.options = metadata, frames, options

    def _folder(self):
        executable = Path(which(str(self.extractor)) or self.extractor).resolve(strict=True)
        # Pin the stream selector, extraction contract, and extractor binary identity.
        key = _json_digest([
            "hevc-annexb-v1", self.receipt["identity"][2], self.stream_index,
            str(executable), stat_identity(executable), self.frames, self.options,
        ])
        return app_documents_dir() / "HDR-Wiederaufnahme" / key

    def _pending_path(self, folder):
        def checkpoint():
            require_running(worker=self.worker)

        if not receipt_matches(self.source, self.receipt):
            raise OSError("Quelle der HDR-Bildanalyse wurde verändert.")
        full_receipt = path_receipt(self.source, checkpoint=checkpoint)
        if not receipt_matches(self.source, self.receipt):
            raise OSError("Quelle der HDR-Bildanalyse wurde verändert.")
        return folder / f"{full_receipt['content']}.json"

    def restore(self, client):
        try:
            folder = self._folder()
            if not any(folder.glob("*.json")):
                return False
            path = self._pending_path(folder)
            if not path.is_file():
                return False
            identity = stat_identity(path)
            record = json.loads(path.read_text(encoding="utf-8"))
            payload = record["metadata"]
            valid, _ = validate_hdr10plus_json_payload(payload)
            if not valid or len(payload["SceneInfo"]) != self.frames or _json_digest(payload) != record["checksum"]:
                raise ValueError("Gespeicherte HDR10+-Metadaten sind ungültig.")
            version = client.probe_version()
            if not version.success or not version.version or version.version != record["generator_version"]:
                return False
            self.metadata.write_text(json.dumps(payload), encoding="utf-8")
            self._loaded = (path, identity)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            self.log(f"HDR10+-Wiederaufnahme nicht möglich: {exc}", "warn")
            return False
        self.log("HDR10+-Bildanalyse aus dem vorherigen Lauf übernommen.", "info")
        return True

    @contextmanager
    def after_scan(self):
        try:
            yield
        except Exception:
            if self.version and self._loaded is None and not stopped(worker=self.worker):
                self._preserve()
            raise
        else:
            if self._loaded is not None:
                self._remove_used_record()

    def _preserve(self):
        try:
            path = self._pending_path(self._folder())
            payload = json.loads(self.metadata.read_text(encoding="utf-8"))
            with file_update_lock(path):
                atomic_write_json(path, {
                    "generator_version": self.version, "checksum": _json_digest(payload), "metadata": payload,
                })
        except (OSError, ValueError, RuntimeError) as exc:
            self.log(f"HDR10+-Bildanalyse konnte nicht für die Wiederaufnahme gesichert werden: {exc}", "warn")
            return
        self.log("HDR10+-Bildanalyse gespeichert. Dieselbe Datei kann mit diesen Einstellungen erneut gestartet werden.", "info")

    def _remove_used_record(self):
        path, identity = self._loaded
        try:
            with file_update_lock(path):
                if stat_identity(path) == identity:
                    path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.log(f"Gesichertes HDR10+-Ergebnis konnte nicht entfernt werden: {exc}", "warn")
