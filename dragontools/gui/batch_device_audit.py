"""Batch source compatibility controls for the read-only rule simulator."""
from collections import Counter

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QTableWidgetItem

from ..core.device_playback import PLAYBACK_ACTIONS, PLAYBACK_PROFILES, assess_source_playback


class BatchDeviceAudit:
    def __init__(self, rows, table, column, refresh_detail):
        self._rows = rows
        self._table = table
        self._column = column
        self._refresh_detail = refresh_detail
        self._results = []
        self.profile = QComboBox()
        self.profile.addItem("Kein Geräteprofil", None)
        for profile in PLAYBACK_PROFILES:
            self.profile.addItem(profile.label, profile)
        self.filter = QComboBox()
        self.filter.addItem("Alle Dateien", None)
        for action, label in PLAYBACK_ACTIONS.items():
            self.filter.addItem(label, action)
        self.summary = QLabel()
        self.layout = QHBoxLayout()
        self.layout.addWidget(QLabel("Geräteprofil für die Quelle"))
        self.layout.addWidget(self.profile)
        self.layout.addWidget(self.filter)
        self.layout.addWidget(self.summary, 1)
        self.profile.currentIndexChanged.connect(self._evaluate)
        self.filter.currentIndexChanged.connect(self._filter_rows)
        self._evaluate()

    def _evaluate(self):
        profile = self.profile.currentData()
        self._results = [
            assess_source_playback(row.get("preview", {}).get("source_playback"), profile)
            for row in self._rows
        ] if profile is not None else []
        self.filter.setEnabled(profile is not None)
        self._table.setColumnHidden(self._column, profile is None)
        counts = Counter(result["action"] for result in self._results)
        self.summary.setText(
            f"{counts['direct']} passend · {counts['unknown']} prüfen · "
            f"{len(self._results) - counts['direct'] - counts['unknown']} anpassen"
            if profile is not None else ""
        )
        self.profile.setToolTip(
            f"Audio bis {profile.max_channels} Kanäle ({', '.join(sorted(profile.audio_codecs))})"
            f" · Untertitel {', '.join(sorted(profile.subtitle_codecs))}"
            if profile is not None else ""
        )
        for index, result in enumerate(self._results):
            item = QTableWidgetItem(PLAYBACK_ACTIONS[result["action"]])
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setToolTip("\n".join(result["details"]))
            self._table.setItem(index, self._column, item)
        self._filter_rows()

    def _filter_rows(self):
        wanted = self.filter.currentData() if self._results else None
        first_visible = None
        for index in range(len(self._rows)):
            show = wanted is None or self._results[index]["action"] == wanted
            self._table.setRowHidden(index, not show)
            if show and first_visible is None:
                first_visible = index
        current = self._table.currentRow()
        if current < 0 or self._table.isRowHidden(current):
            self._table.clearSelection()
            if first_visible is not None:
                self._table.selectRow(first_visible)
        self._refresh_detail()

    def result_for(self, index):
        if not self._results or not 0 <= index < len(self._results):
            return None
        result = self._results[index]
        return {
            "profile": self.profile.currentText(),
            "status": PLAYBACK_ACTIONS[result["action"]],
            "details": result["details"],
        }

    def report_rows(self):
        return [{**row, "device_playback": self.result_for(index)} for index, row in enumerate(self._rows)]
