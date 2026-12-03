"""Batch source compatibility controls for the read-only rule simulator."""
from collections import Counter

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QTableWidgetItem

from ..core.device_playback import PLAYBACK_ACTIONS, PLAYBACK_PROFILES, assess_source_playback
from ..core.planned_playback import planned_playback_details
from ..core.playback_profile_store import PlaybackProfileStore
from .playback_profile_dialog import PlaybackProfileDialog


class BatchDeviceAudit:
    def __init__(self, rows, table, column, refresh_detail, *, store=None):
        self._rows = rows
        self._table = table
        self._column = column
        self._refresh_detail = refresh_detail
        self._results = []
        self._planned_results = []
        self._store = store if store is not None else PlaybackProfileStore()
        self._load_error = ""
        self.profile = QComboBox()
        self.profile.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profile.setMinimumContentsLength(25)
        self.filter = QComboBox()
        self.filter.setToolTip("Nach der Geräteprüfung der Quelldatei filtern.")
        self.filter.addItem("Alle Dateien", None)
        for action, label in PLAYBACK_ACTIONS.items():
            self.filter.addItem(label, action)
        self.summary = QLabel()
        self._manage = QPushButton("Geräteprofile …")
        menu = QMenu(self._manage)
        menu.addAction("Neues Profil aus Auswahl …", self._create_profile)
        self._edit = menu.addAction("Ausgewähltes Profil bearbeiten …", self._edit_profile)
        self._delete = menu.addAction("Ausgewähltes Profil löschen …", self._delete_profile)
        self._manage.setMenu(menu)
        self.layout = QHBoxLayout()
        self.layout.addWidget(QLabel("Geräteprofil"))
        self.layout.addWidget(self.profile)
        self.layout.addWidget(self._manage)
        self.layout.addWidget(self.filter)
        self.layout.addWidget(self.summary, 1)
        self.profile.currentIndexChanged.connect(self._evaluate)
        self.filter.currentIndexChanged.connect(self._filter_rows)
        self._reload_profiles()

    def _reload_profiles(self, key=None):
        try:
            custom = self._store.load()
        except (OSError, ValueError) as exc:
            self._load_error = str(exc)
            custom = ()
        else:
            self._load_error = ""
        self._replace_profiles(custom, key)

    def _replace_profiles(self, custom, key):
        with QSignalBlocker(self.profile):
            self.profile.clear()
            self.profile.addItem("Kein Geräteprofil", None)
            for profile in (*PLAYBACK_PROFILES, *custom):
                self.profile.addItem(profile.label, profile)
                if profile.key == key:
                    self.profile.setCurrentIndex(self.profile.count() - 1)
        self._evaluate()

    def _create_profile(self):
        self._open_editor()

    def _edit_profile(self):
        self._open_editor(previous=self.profile.currentData())

    def _open_editor(self, *, previous=None):
        template = self.profile.currentData()
        if self._load_error:
            self._reload_profiles(template.key if template is not None else None)
            if self._load_error:
                QMessageBox.warning(self._table.window(), "Geräteprofile konnten nicht geladen werden", self._load_error)
                return
        dialog = PlaybackProfileDialog(self._store, template=template, previous=previous, parent=self._table.window())
        if dialog.exec():
            self._replace_profiles(dialog.profiles, dialog.saved_profile.key)
        else:
            self._reload_profiles(template.key if template is not None else None)

    def _delete_profile(self):
        profile = self.profile.currentData()
        if profile is None or profile in PLAYBACK_PROFILES:
            return
        parent = self._table.window()
        answer = QMessageBox.question(parent, "Geräteprofil löschen", f"Profil „{profile.label}“ löschen?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            custom = self._store.change(profile, None)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(parent, "Geräteprofil konnte nicht gelöscht werden", str(exc))
            self._reload_profiles(profile.key)
        else:
            self._replace_profiles(custom, None)

    def _evaluate(self):
        profile = self.profile.currentData()
        is_custom = profile is not None and profile not in PLAYBACK_PROFILES
        self._edit.setEnabled(is_custom)
        self._delete.setEnabled(is_custom)
        self._manage.setToolTip(self._load_error or "Geräteprofile anlegen, bearbeiten oder löschen")
        self._results = [
            assess_source_playback(row.get("preview", {}).get("source_playback"), profile)
            for row in self._rows
        ] if profile is not None else []
        self._planned_results = [
            assess_source_playback(planned_playback_details(row.get("preview") or {}), profile)
            for row in self._rows
        ] if profile is not None else []
        self.filter.setEnabled(profile is not None)
        self._table.setColumnHidden(self._column, profile is None)
        self._table.setColumnHidden(self._column + 1, profile is None)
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
        for column, results in ((self._column, self._results), (self._column + 1, self._planned_results)):
            for index, result in enumerate(results):
                label = (_planned_label(result) if column != self._column else PLAYBACK_ACTIONS[result["action"]])
                item = QTableWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, index)
                item.setToolTip("\n".join(result["details"]))
                self._table.setItem(index, column, item)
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
        planned = self._planned_results[index]
        return {
            "profile": self.profile.currentText(),
            "status": PLAYBACK_ACTIONS[result["action"]],
            "details": result["details"],
            "planned_status": _planned_label(planned),
            "planned_details": planned["details"],
        }

    def report_rows(self):
        return [{**row, "device_playback": self.result_for(index)} for index, row in enumerate(self._rows)]


def _planned_label(result):
    return "Voraussichtlich passend" if result["action"] == "direct" else PLAYBACK_ACTIONS[result["action"]]
