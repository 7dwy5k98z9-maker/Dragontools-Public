"""Search DragonTools log files by entry, date and operation."""
from datetime import date, datetime
from pathlib import Path
import re

from PyQt6.QtCore import QDate, QThread, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.logger_paths import log_base_from_settings


_CATEGORIES = {
    "Alle Einträge": "",
    "Konvertiert": r"^\s*✅\s*(?:konvertiert|original ersetzt):",
    "SDR → HDR": r"sdr\s*(?:→|->)\s*hdr.*(?:angewendet|aktiv|abgeschlossen)|voll-datei-job gestartet",
    "HDR10+ erstellt": r"hdr(?:10)?\+.*(?:analyse abgeschlossen|erfolgreich erstellt|metadaten erstellt|profil [ab] erzeugt und)",
    "Strip-Only": r"(?:nur remuxen.*aktiv|verarbeitung: strip-only|strip-only: video-copy)",
    "Nur verschieben": r"nur verschieben|zum verschieben bereit|verschiebebereit|move[- ]only",
    "Verschoben": r"\bverschoben:",
    "Original überschreiben deaktiviert": r"original (?:ersetzen|überschreiben)\s*:\s*(?:nein|aus|false)|überschreiben deaktiviert",
}
_DATE = re.compile(r"(?<!\d)(?:(\d{2})\.(\d{2})\.(20\d{2})|(20\d{2})[-_]?(\d{2})[-_]?(\d{2}))(?!\d)")
_FILE_CONTEXT = re.compile(r"(?:▶\s*(?:Quelle|Datei\s*\[.+?\])|^Datei|▶\s*Move):\s*", re.IGNORECASE)
_FILE_RESULT = re.compile(r"^\s*✅\s*(?:konvertiert|original ersetzt|verschoben):", re.IGNORECASE)
_HDR_OUTPUT = re.compile(r"HDR10\+:\s*Extrahiere Metadaten aus (?P<name>.+?)\s*…", re.IGNORECASE)


def _entry_date(text):
    match = _DATE.search(text)
    if not match:
        return None
    day, month, year, iso_year, iso_month, iso_day = match.groups()
    try:
        return date(int(year or iso_year), int(month or iso_month), int(day or iso_day))
    except ValueError:
        return None


class LogSearchWorker(QThread):
    def __init__(self, root, query, kind, start, end, parent):
        super().__init__(parent)
        self.root, self.query = root, query.casefold()
        self.pattern = re.compile(_CATEGORIES[kind], re.IGNORECASE)
        self.hdr_created = kind == "HDR10+ erstellt"
        self.first, self.last = start, end
        self.rows = []
        self.error = ""

    def run(self):
        try:
            for path in self.root.rglob("*"):
                if self.isInterruptionRequested() or len(self.rows) >= 3000:
                    break
                if path.suffix.casefold() not in {".txt", ".log", ".jsonl"} or not path.is_file():
                    continue
                self._search_file(path)
        except OSError as exc:
            self.error = str(exc)

    def _search_file(self, path):
        context = ""
        hdr_context = ("", 0)
        try:
            current_date = next((value for part in reversed(path.parts) if (value := _entry_date(part))),
                                None) or datetime.fromtimestamp(path.stat().st_mtime).date()
            with path.open(encoding="utf-8-sig", errors="replace") as log:
                for number, line in enumerate(log, 1):
                    if self.isInterruptionRequested() or len(self.rows) >= 3000:
                        return
                    line_date = _entry_date(line) if any(word in line for word in ("Start:", "Zeitpunkt:", "Startzeit:", "Uhr")) else None
                    current_date = line_date or current_date
                    if _FILE_CONTEXT.search(line):
                        context = line.strip()
                    search_context = "" if _FILE_RESULT.search(line) else context
                    if hdr_source := _HDR_OUTPUT.search(line):
                        hdr_context = (hdr_source["name"], number)
                    if self.hdr_created and 0 < number - hdr_context[1] <= 12 and hdr_context[0]:
                        search_context = hdr_context[0]
                    if ((self.first is None or self.first <= current_date <= self.last)
                            and self.pattern.search(line)
                            and self.query in f"{path.name} {search_context} {line}".casefold()):
                        self.rows.append((current_date.isoformat(), path, number, line.strip(), search_context))
        except OSError:
            return


class LogSearchDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Protokolle durchsuchen")
        self.resize(1100, 670)
        self._worker = None
        self._root = log_base_from_settings() / "Logging"
        self._rows = []
        root = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Dateiname oder Suchtext")
        self.category = QComboBox()
        self.category.addItems(_CATEGORIES)
        self.start_date = QDateEdit(QDate.currentDate().addDays(-7))
        self.end_date = QDateEdit(QDate.currentDate())
        self.all_dates = QCheckBox("Alle Daten")
        self.all_dates.setChecked(True)
        for field in (self.start_date, self.end_date):
            field.setCalendarPopup(True)
            field.setEnabled(False)
            self.all_dates.toggled.connect(field.setDisabled)
        self.search = QPushButton("Suchen")
        for control in (self.query, self.category, self.all_dates, QLabel("Von"), self.start_date, QLabel("Bis"),
                        self.end_date, self.search):
            filters.addWidget(control)
        root.addLayout(filters)
        self.results = QTableWidget(0, 4)
        self.results.setHorizontalHeaderLabels(["Datum", "Protokoll", "Zeile", "Eintrag"])
        self.results.horizontalHeader().setStretchLastSection(True)
        self.results.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.results.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.results, 2)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        root.addWidget(self.details, 1)
        self.status = QLabel(str(self._root))
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.search.clicked.connect(self._start)
        self.query.returnPressed.connect(self._start)
        self.results.currentCellChanged.connect(self._preview)
        self.results.cellDoubleClicked.connect(self._open_log)

    def _start(self):
        if self._worker is not None:
            self._worker.requestInterruption()
            return
        first, last = self.start_date.date().toPyDate(), self.end_date.date().toPyDate()
        if self.all_dates.isChecked():
            first = last = None
        elif first > last:
            self.status.setText("Das Startdatum muss vor oder auf dem Enddatum liegen.")
            return
        self._worker = LogSearchWorker(Path(self._root), self.query.text().strip(),
                                       self.category.currentText(), first, last, self)
        self._worker.finished.connect(self._finished)
        self.search.setText("Suche abbrechen")
        self.status.setText("Protokolle werden durchsucht …")
        self._worker.start()

    def _finished(self):
        job = self._worker
        self._worker = None
        self._rows = sorted(job.rows, key=lambda row: row[0], reverse=True)
        job.deleteLater()
        self.search.setText("Suchen")
        self.results.setRowCount(len(self._rows))
        for index, (day, path, number, line, _context) in enumerate(self._rows):
            for column, value in enumerate((day, path.name, str(number), line)):
                self.results.setItem(index, column, QTableWidgetItem(value))
        self.status.setText(job.error or f"{len(self._rows)} Treffer (bis zu 3.000 pro Suche)")
        if self._rows:
            self.results.setCurrentCell(0, 0)
        else:
            self.details.clear()

    def _preview(self, row, *_args):
        if 0 <= row < len(self._rows):
            _day, path, number, line, context = self._rows[row]
            self.details.setPlainText(f"{path}\nZeile {number}\n{context}\n\n{line}")

    def _open_log(self, row, _column):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._rows[row][1])))

    def reject(self):
        if self._worker is not None:
            self._worker.requestInterruption()
            return
        super().reject()
