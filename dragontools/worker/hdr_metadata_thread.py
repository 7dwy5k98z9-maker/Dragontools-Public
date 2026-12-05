"""Cancellable batch runner for the HDR metadata tab."""

from pathlib import Path
from time import monotonic

from PyQt6.QtCore import pyqtSignal

from ..core.job_journal_storage import unique_archive_path
from ..core.logger import create_worker_logger
from ..core.logger_paths import _fd
from ..core.move_companion_discovery import discover_move_companions
from ..core.scheduled_moves import save_scheduled_output, update_scheduled_run
from .base_worker import BaseWorker
from .dv81_generation_service import HDRMetadataRemuxService, hdr_metadata_output_path


class HDRMetadataThread(BaseWorker):
    move_scheduled = pyqtSignal(object)

    def __init__(
        self, files, *, tools, hdr10plus, dv81, encoder_options, replace_original,
        move_run=None, move_target="", parent=None,
    ):
        super().__init__(parent)
        self.files = tuple(files)
        self.hdr10plus = hdr10plus
        self.dv81 = dv81
        self.encoder_options = dict(encoder_options)
        self.replace_original = replace_original
        self.move_run = move_run
        self.move_target = move_target
        self._waiting_for_batch = False
        self._logger = create_worker_logger(gui_callback=self.log_line.emit, job_name="Bildmetadaten")
        self.service = HDRMetadataRemuxService(tools=tools, logger=self._log, worker=self)

    def _log(self, message, level="info"):
        if level == "info":
            self._logger.info_short(message)
        else:
            super()._log(message, level)

    def run(self):
        started = monotonic()
        for index, path in enumerate(self.files, 1):
            if self.abort_requested:
                break
            source = Path(path)
            file_started = monotonic()
            self._log(f"▶ {source.name}")
            try:
                output = source if self.replace_original else unique_archive_path(
                    hdr_metadata_output_path(source, hdr10plus=self.hdr10plus, dv81=self.dv81)
                )
                result = self.service.remux(
                    source, output, hdr10plus=self.hdr10plus, dv81=self.dv81,
                    encoder_options=self.encoder_options, replace_original=self.replace_original,
                )
                if result.duration_s is not None:
                    self._log(f"Videolaufzeit {_fd(result.duration_s)}")
                if result.output is not None and self.move_run is not None:
                    self._schedule_move(source, result.output, index)
            except Exception as exc:
                self._log(f"{source.name}: {exc}", "error")
            self._log(f"Verarbeitungsdauer {_fd(monotonic() - file_started)}")
            self.progress.emit(index)
        if self._waiting_for_batch:
            if self.abort_requested:
                self._log("Die fertigen Dateien bleiben im gespeicherten Verschiebeplan.", "warn")
            else:
                try:
                    update_scheduled_run(self.move_run["run_id"], finished=True)
                    self.move_scheduled.emit({**self.move_run, "conversion_finished": True})
                except (OSError, ValueError, TypeError) as exc:
                    self._log(f"Verschiebeplan wartet auf Wiederaufnahme: {exc}", "warn")
        self._log(f"Gesamtdauer {_fd(monotonic() - started)}")
        self._log("Abgebrochen." if self.abort_requested else "Verarbeitung abgeschlossen.")

    def _schedule_move(self, source, output, index):
        run = self.move_run
        batch = run["timing"] == "all"
        if not batch:
            run = {**run, "run_id": f"{run['run_id']}_{index}", "conversion_finished": True}
        companions = discover_move_companions(output)
        target = {"target": self.move_target} if self.move_target else None
        try:
            save_scheduled_output(run, str(source), str(output), companions, target)
        except (OSError, ValueError, TypeError) as exc:
            self._log(f"Ausgabe gespeichert. Verschiebeplan konnte nicht angelegt werden: {exc}", "warn")
            return
        self._log(f"Zum Verschieben vorgemerkt: {output.name}")
        if batch:
            self._waiting_for_batch = True
        else:
            self.move_scheduled.emit(run)
