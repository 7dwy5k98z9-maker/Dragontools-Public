"""Editable MediaInfo attempts in the global settings dialog."""
from __future__ import annotations

from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QGroupBox, QHeaderView, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ...core.mediainfo_probe_settings import (
    DEFAULT_MEDIAINFO_PROBES, MAX_PROBE_TIMEOUT_S, MediaInfoAttempt, MediaInfoProbeSettings,
    parse_mediainfo_speed, read_mediainfo_probe_settings, write_mediainfo_probe_settings,
)
from .base import SettingsSection


class MediaAnalysisSection(SettingsSection):
    section_keys = ("media_analysis",)

    def build(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Medienanalyse")
        self.dialog._section_widgets["media_analysis"] = group
        form = QVBoxLayout(group)
        self.order = QComboBox()
        self.order.addItem("ffprobe zuerst (schnelle Vorschau)", False)
        self.order.addItem("MediaInfo zuerst, anschließend ffprobe", True)
        self.order.setAccessibleName("Reihenfolge der Medienanalyse")
        form.addWidget(self.order)
        hint = QLabel(
            "Die Versuche laufen von oben nach unten. Beim ersten Ergebnis endet die MediaInfo-Suche. "
            "Ein Doppelklick bearbeitet einen Wert. Gib als ParseSpeed „Standard“ oder 0 bis 1 ein. "
            "Eine leere Liste überspringt MediaInfo. Bei Matroska springt MKVToolNix ein, wenn ffprobe keine Spuren liefert."
        )
        hint.setWordWrap(True)
        form.addWidget(hint)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["ParseSpeed", "Zeitlimit in Sekunden"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(155)
        form.addWidget(self.table)

        buttons = QHBoxLayout()
        for label, slot in (
            ("Hinzufügen", lambda: self._add_attempt(MediaInfoAttempt("0.1", 10))),
            ("Entfernen", self._remove_selected),
            ("Nach oben", lambda: self._move_selected(-1)),
            ("Nach unten", lambda: self._move_selected(1)),
            ("Standardwerte", lambda: self._show_plan(DEFAULT_MEDIAINFO_PROBES)),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        form.addLayout(buttons)
        layout.addWidget(group)

    def load(self) -> None:
        self._show_plan(read_mediainfo_probe_settings(self.settings))

    def save(self) -> bool:
        attempts = []
        for row in range(self.table.rowCount()):
            try:
                speed = parse_mediainfo_speed(self.table.item(row, 0).text())
                timeout = int(self.table.item(row, 1).text())
                if not 1 <= timeout <= MAX_PROBE_TIMEOUT_S:
                    raise ValueError
            except ValueError:
                QMessageBox.warning(
                    self.dialog,
                    "Medienanalyse",
                    f"Versuch {row + 1} braucht „Standard“ oder einen ParseSpeed von 0 bis 1 "
                    "sowie ein positives Zeitlimit in ganzen Sekunden.",
                )
                self.table.setCurrentCell(row, 0)
                return False
            attempts.append(MediaInfoAttempt(speed, timeout))
        write_mediainfo_probe_settings(
            self.settings, MediaInfoProbeSettings(tuple(attempts), self.order.currentData()),
        )
        return True

    def _show_plan(self, plan: MediaInfoProbeSettings) -> None:
        self.order.setCurrentIndex(self.order.findData(plan.mediainfo_first))
        self.table.setRowCount(0)
        for attempt in plan.attempts:
            self._add_attempt(attempt)
        if self.table.rowCount():
            self.table.setCurrentCell(0, 0)

    def _add_attempt(self, attempt: MediaInfoAttempt) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(attempt.parse_speed or "Standard"))
        self.table.setItem(row, 1, QTableWidgetItem(str(attempt.timeout_s)))
        self.table.setCurrentCell(row, 0)

    def _remove_selected(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def _move_selected(self, direction: int) -> None:
        row = self.table.currentRow()
        target = row + direction
        if row < 0 or not 0 <= target < self.table.rowCount():
            return
        for column in range(self.table.columnCount()):
            current = self.table.takeItem(row, column)
            adjacent = self.table.takeItem(target, column)
            self.table.setItem(row, column, adjacent)
            self.table.setItem(target, column, current)
        self.table.setCurrentCell(target, 0)
