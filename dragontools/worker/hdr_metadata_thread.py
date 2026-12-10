"""Cancellable batch runner for the HDR metadata tab."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from time import monotonic

from PyQt6.QtCore import pyqtSignal

from ..core.logger import create_worker_logger
from ..core.logger_paths import _fd
from ..core.move_companion_discovery import discover_move_companions
from ..core.path_syntax import path_compare_key
from ..core.scheduled_moves import save_scheduled_output, update_scheduled_run
from .base_worker import BaseWorker
from .dv81_generation_service import HDRMetadataRemuxService, hdr_metadata_output_path
from .job_process_owner import JobProcessOwner
from .output_path_service import reserve_unique_output_path, release_output_path_reservation
from .worker_events import emit_file_phase


_MAX_PARALLEL_FILES = 3


class HDRMetadataThread(BaseWorker):
    move_scheduled = pyqtSignal(object)
    worker_event = pyqtSignal(object)
    file_outcome = pyqtSignal(str, str, str)

    def __init__(
        self, files, *, tools, hdr10plus, dv81, encoder_options, replace_original,
        move_run=None, move_target="", hdrplus_edit=None, parent=None,
    ):
        super().__init__(parent)
        self.files = tuple({path_compare_key(str(path)): path for path in files}.values())
        self._tools = tools
        self.hdr10plus = hdr10plus
        self.dv81 = dv81
        self.hdrplus_edit = hdrplus_edit
        self.encoder_options = dict(encoder_options)
        self.replace_original = replace_original
        self.move_run = move_run
        self.move_target = move_target
        self._waiting_for_batch = False
        self._logger = create_worker_logger(gui_callback=self.log_line.emit, job_name="Bildmetadaten")

    def _log(self, message, level="info"):
        if level == "info":
            self._logger.info_short(message)
        else:
            super()._log(message, level)

    def run(self):
        started = monotonic()
        counts = {"Gespeichert": 0, "Bereits vorhanden": 0, "Fehler": 0, "Abgebrochen": 0}
        if self.files and not self.abort_requested:
            with ThreadPoolExecutor(max_workers=min(_MAX_PARALLEL_FILES, len(self.files))) as pool:
                pending = {
                    pool.submit(self._process_file, Path(path)): (index, Path(path))
                    for index, path in enumerate(self.files, 1)
                }
                for future in as_completed(pending):
                    outcome = future.result()
                    if outcome is None:
                        continue
                    index, source = pending[future]
                    status, details = outcome
                    if status == "Gespeichert" and self.move_run is not None:
                        self._schedule_move(source, Path(details), index)
                    counts[status] += 1
                    self.file_outcome.emit(str(source), status, details)
                    self.progress.emit(sum(counts.values()))
        self._finish_batch_move()
        self._log(f"Gesamtdauer {_fd(monotonic() - started)}")
        summary = (f"{counts['Gespeichert']} gespeichert · {counts['Bereits vorhanden']} bereits vorhanden"
                   f" · {counts['Fehler']} Fehler")
        self._log(f"{'Abgebrochen' if self.abort_requested else 'Verarbeitung beendet'} · {summary}")

    def _finish_batch_move(self):
        if self._waiting_for_batch:
            if self.abort_requested:
                self._log("Die fertigen Dateien bleiben im gespeicherten Verschiebeplan.", "warn")
            else:
                try:
                    update_scheduled_run(self.move_run["run_id"], finished=True)
                    self.move_scheduled.emit({**self.move_run, "conversion_finished": True})
                except (OSError, ValueError, TypeError) as exc:
                    self._log(f"Verschiebeplan wartet auf Wiederaufnahme: {exc}", "warn")

    def _process_file(self, source):
        if self.abort_requested:
            return None
        started = monotonic()
        reserved = None
        self._log(f"▶ {source.name}")
        try:
            if not self.replace_original:
                output = hdr_metadata_output_path(
                    source, hdr10plus=self.hdr10plus, dv81=self.dv81, hdrplus_edit=self.hdrplus_edit,
                )
                reserved = reserve_unique_output_path(output, first_suffix=2)
            owner = JobProcessOwner(self)
            owner.worker_event = self.worker_event
            service = HDRMetadataRemuxService(tools=self._tools, logger=self._log, worker=owner)
            emit_file_phase(owner, source, "Metadaten vorbereiten")
            result = self._remux(service, source, reserved or source)
        except Exception as exc:
            self._log(f"{source.name}: {exc}", "error")
            return ("Abgebrochen" if self.abort_requested else "Fehler"), str(exc)
        finally:
            release_output_path_reservation(reserved)
            self._log(f"{source.name}: Verarbeitungsdauer {_fd(monotonic() - started)}")
        if result.duration_s is not None:
            self._log(f"{source.name}: Videolaufzeit {_fd(result.duration_s)}")
        if result.output is None:
            return "Bereits vorhanden", ""
        return "Gespeichert", str(result.output)

    def _remux(self, service, source, output):
        options = dict(encoder_options=self.encoder_options, replace_original=self.replace_original)
        if self.hdrplus_edit:
            return service.edit_hdr10plus(source, output, action=self.hdrplus_edit, **options)
        return service.remux(source, output, hdr10plus=self.hdr10plus, dv81=self.dv81, **options)

    def _schedule_move(self, source, output, index):
        run = self.move_run
        batch = run["timing"] == "all"
        if not batch:
            run = {**run, "run_id": f"{run['run_id']}_{index}", "conversion_finished": True}
        try:
            companions = discover_move_companions(output)
            target = {"target": self.move_target} if self.move_target else None
            save_scheduled_output(run, str(source), str(output), companions, target)
        except (OSError, ValueError, TypeError) as exc:
            self._log(f"Ausgabe gespeichert. Verschiebeplan konnte nicht angelegt werden: {exc}", "warn")
            return
        self._log(f"Zum Verschieben vorgemerkt: {output.name}")
        if batch:
            self._waiting_for_batch = True
        else:
            self.move_scheduled.emit(run)
