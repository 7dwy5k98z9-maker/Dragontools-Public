"""Read live Jellyfin playback and launch local comparison clips from the GUI."""
from pathlib import Path

from PyQt6.QtWidgets import (
    QDialog, QFileDialog, QInputDialog, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core.jellyfin_api import JellyfinClient
from ..core.jellyfin_playback_diagnostics import playback_diagnostics
from ..core.media_library_path_mappings import load_path_mappings
from ..core.settings_access import app_qsettings, settings_int, settings_text
from ..core.settings_conversion import DEFAULT_HDR10PLUS_TARGET_NITS, SET_KEY_HDR10PLUS_TARGET_NITS
from ..core.settings_jellyfin import SET_KEY_JELLYFIN_API_KEY, SET_KEY_JELLYFIN_SERVER_URL
from ..core.settings_media_library import SET_KEY_MEDIA_LIBRARY_PATH_MAPPINGS
from ..core.tool_paths import get_tool_paths
from ..worker.base_worker import BaseWorker
from ..worker.playback_test import PlaybackTestWorker
from .dialog_ownership import exec_owned_dialog


_workers = set()


def active_playback_workers():
    return tuple(_workers)


def _start(worker):
    def clean_up():
        _workers.discard(worker)
        worker.deleteLater()

    _workers.add(worker)
    worker.finished.connect(clean_up)
    try:
        worker.start()
    except RuntimeError:
        clean_up()
        raise


class _JellyfinPlaybackWorker(BaseWorker):
    def __init__(self, path, url, key, mappings):
        super().__init__()
        self.path, self.url, self.key, self.mappings = path, url, key, mappings

    def run(self):
        try:
            sessions = JellyfinClient(self.url, self.key, timeout=5, max_attempts=1).get_sessions()
            rows = playback_diagnostics(sessions, self.path, self.mappings)
        except Exception as exc:
            self.log_line.emit(f"Wiedergabestatus konnte nicht gelesen werden. {exc}")
        else:
            self.finished_with_result.emit(rows)


class JellyfinPlaybackPanel(QWidget):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self._path = path
        layout = QVBoxLayout(self)
        self._button = QPushButton("Aktive Wiedergabe abrufen", self)
        self._button.clicked.connect(self._refresh)
        self._text = QPlainTextEdit(self)
        self._text.setReadOnly(True)
        self._text.setPlainText("Starte die Wiedergabe am Fernseher und rufe anschließend den Status ab.")
        layout.addWidget(self._button)
        layout.addWidget(self._text)

    def _refresh(self):
        settings = app_qsettings()
        url = settings_text(settings, SET_KEY_JELLYFIN_SERVER_URL, "")
        key = settings_text(settings, SET_KEY_JELLYFIN_API_KEY, "")
        if not (url and key):
            self._text.setPlainText("Bitte Jellyfin-Server und API-Schlüssel in den Einstellungen hinterlegen.")
            return
        mappings = load_path_mappings(settings_text(settings, SET_KEY_MEDIA_LIBRARY_PATH_MAPPINGS, ""))
        worker = _JellyfinPlaybackWorker(self._path, url, key, mappings)
        self._button.setEnabled(False)
        self._text.setPlainText("Jellyfin-Sitzungen werden abgerufen …")
        worker.log_line.connect(self._text.setPlainText)
        worker.finished_with_result.connect(self._show_result)
        worker.finished.connect(self._finish_refresh)
        _start(worker)

    def _finish_refresh(self):
        self._button.setEnabled(True)

    def _show_result(self, rows):
        output = []
        for row in rows:
            match = " · diese Datei" if row.matches_file else ""
            reasons = ", ".join(row.reasons)
            reason_line = f"\nJellyfin meldet {reasons}" if reasons else ""
            output.append(f"{row.device}{match}\n{row.title} · {row.method}{reason_line}")
        self._text.setPlainText("\n\n".join(output) if output else "Jellyfin meldet gerade keine aktive Wiedergabe.")


class _PlaybackTestDialog(QDialog):
    def __init__(self, parent, path, directory, nits):
        super().__init__(parent)
        self.setWindowTitle(f"Wiedergabetest · {Path(path).name}")
        self.resize(650, 310)
        self._worker = PlaybackTestWorker(path, directory, get_tool_paths(), nits)
        layout = QVBoxLayout(self)
        self._log = QPlainTextEdit(self)
        self._log.setReadOnly(True)
        self._log.setPlainText("Erzeuge kurze MKV-Varianten mit der Standardtonspur …")
        self._close = QPushButton("Abbrechen", self)
        self._close.clicked.connect(self.reject)
        layout.addWidget(self._log)
        layout.addWidget(self._close)
        self._worker.log_line.connect(self._log.appendPlainText)
        self._worker.finished_with_result.connect(self._show_target)
        self._worker.finished.connect(self._finished)

    def _show_target(self, target):
        self._log.appendPlainText(f"Testdateien gespeichert in\n{target}")

    def _finished(self):
        self._worker = None
        self._close.setText("Schließen")

    def reject(self):
        if self._worker is not None:
            self._worker.request_abort()
        super().reject()


def show_playback_test(parent, path):
    directory = QFileDialog.getExistingDirectory(parent, "Zielordner für kurze Testdateien wählen")
    if not directory:
        return
    default = settings_int(app_qsettings(), SET_KEY_HDR10PLUS_TARGET_NITS, DEFAULT_HDR10PLUS_TARGET_NITS,
                           minimum=1, maximum=10000)
    nits, accepted = QInputDialog.getInt(parent, "HDR10+ Profil B", "Referenzhelligkeit (Nits)", default, 1, 10000)
    if not accepted:
        return
    dialog = _PlaybackTestDialog(parent, path, directory, nits)
    _start(dialog._worker)
    exec_owned_dialog(dialog)
