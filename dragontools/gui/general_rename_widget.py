"""Independent, type-agnostic rename queue with an explicit preview step."""
from __future__ import annotations

import os
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox, QTableView, QVBoxLayout, QWidget,
)

from ..core.general_rename import RenameRow, apply_general_rename, preview_general_rename, preview_undo_rename
from ..core.general_rename_history import RenameHistory
from ..core.general_rename_presets import EPISODE_OFFSET_LIMIT, RenamePreset, RenamePresetStore
from .dialog_ownership import exec_owned_dialog
from .general_rename_pattern import compile_filename_substitution
from .general_rename_table import GeneralRenameTable
from .utility_worker_start import owned_utility_start, start_utility_worker, utility_workers


class _RenameTask(QThread):
    progress = pyqtSignal(int)

    def __init__(self, label, work):
        super().__init__(QApplication.instance())
        self.setObjectName(label)
        self._work = work
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self._work(self.isInterruptionRequested, self.progress.emit)
        except Exception as exc:
            self.error = str(exc)


def _apply_rows(rows, should_stop, progress, *, capture_undo=False):
    position = 0
    last_progress = time.monotonic()
    results = list(rows)
    for index, row in sorted(enumerate(results), key=lambda entry: entry[1].apply_order):
        if row.status == "ready":
            if should_stop():
                row = RenameRow(row.source)
            else:
                try:
                    row = apply_general_rename(row, capture_undo=capture_undo)
                except Exception as exc:
                    row = replace(row, status="failed", detail=str(exc))
                position += 1
                now = time.monotonic()
                if now - last_progress >= 0.1:
                    progress(position)
                    last_progress = now
        results[index] = row
    progress(position)
    return results


class GeneralRenameWidget(QWidget):
    def __init__(self, *, preset_store=None, history=None):
        super().__init__()
        self._preset_store = preset_store or RenamePresetStore()
        self._history = history or RenameHistory()
        self._thread = None
        self._job_kind = ""
        self._ready_count = 0
        self._has_results = False
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)

        self._add = QPushButton("Dateien hinzufügen …")
        self._remove = QPushButton("Auswahl entfernen")
        self._clear = QPushButton("Liste leeren")
        file_actions = QHBoxLayout()
        for button in (self._add, self._remove, self._clear):
            file_actions.addWidget(button)
        file_actions.addStretch()
        layout.addLayout(file_actions)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Suchtext oder Muster für den Dateinamen")
        self.replacement = QLineEdit()
        self.replacement.setPlaceholderText("Ersatztext für den Dateinamen")
        self.regex = QCheckBox("Regulärer Ausdruck")
        self.regex.setToolTip(r"Gruppen im Ersatztext als \1 oder \g<name> verwenden.")
        self.case_sensitive = QCheckBox("Groß-/Kleinschreibung beachten")
        options = QHBoxLayout()
        options.addWidget(self.regex)
        options.addWidget(self.case_sensitive)
        options.addStretch()
        form = QFormLayout()
        self.preset_combo = QComboBox()
        self.preset_save_button = QPushButton("Regelsatz speichern …")
        preset_actions = QHBoxLayout()
        preset_actions.addWidget(self.preset_combo, 1)
        preset_actions.addWidget(self.preset_save_button)
        form.addRow("Regelsatz", preset_actions)
        form.addRow("Suchen", self.search)
        form.addRow("Ersetzen durch", self.replacement)
        form.addRow(options)
        self.episode_offset = QSpinBox()
        self.episode_offset.setRange(-EPISODE_OFFSET_LIMIT, EPISODE_OFFSET_LIMIT)
        self.episode_offset.setToolTip(
            "Verschiebt Episodennummern wie S01E02 oder 1x02. Negative Werte zählen herunter. "
            "Bei 0 bleiben die Nummern gleich. Das Suchfeld darf für einen reinen Versatz leer bleiben."
        )
        form.addRow("Episodenversatz", self.episode_offset)
        layout.addLayout(form)

        self.table = QTableView()
        self.model = GeneralRenameTable(self.table)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for index, width in enumerate((220, 220, 205, 230)):
            header.resizeSection(index, width)
        layout.addWidget(self.table, 1)

        self.status = QLabel("Dateien hinzufügen oder hier ablegen.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.progress = QProgressBar()
        self.progress.hide()
        self.preview_button = QPushButton("Vorschau")
        self.apply_button = QPushButton("Umbenennen …")
        self.undo_button = QPushButton("Rücknahme …")
        self.stop_button = QPushButton("Abbrechen")
        actions = QHBoxLayout()
        actions.addWidget(self.preview_button)
        actions.addWidget(self.apply_button)
        actions.addWidget(self.undo_button)
        actions.addWidget(self.stop_button)
        actions.addStretch()
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addLayout(actions)

        self._add.clicked.connect(self._choose_files)
        self._remove.clicked.connect(self._remove_selection)
        self._clear.clicked.connect(self._clear_files)
        self.preview_button.clicked.connect(self._preview)
        self.apply_button.clicked.connect(self._apply)
        self.undo_button.clicked.connect(self._select_undo)
        self.stop_button.clicked.connect(self._cancel)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.search.textChanged.connect(self._invalidate_preview)
        self.replacement.textChanged.connect(self._invalidate_preview)
        self.regex.toggled.connect(self._invalidate_preview)
        self.case_sensitive.toggled.connect(self._invalidate_preview)
        self.episode_offset.valueChanged.connect(self._invalidate_preview)
        self.preset_combo.activated.connect(self._load_preset)
        self.preset_save_button.clicked.connect(self._save_preset)
        self._refresh_presets()
        self.set_utility_running(False)

    def iter_shutdown_workers(self):
        return utility_workers(self, "_thread")

    def showEvent(self, event):
        super().showEvent(event)
        if self._thread is None:
            current = self.preset_combo.currentData()
            self._refresh_presets(current.name if current is not None else "")

    def set_utility_running(self, running):
        for control in (self._add, self.search, self.replacement, self.regex, self.case_sensitive,
                        self.episode_offset, self.preset_combo, self.table):
            control.setEnabled(not running)
        has_rule = bool(self.search.text() or self.episode_offset.value())
        self.preset_save_button.setEnabled(not running and has_rule)
        self._clear.setEnabled(not running and bool(self.model.rows))
        self.preview_button.setEnabled(not running and bool(self.model.rows) and has_rule)
        self.apply_button.setEnabled(not running and bool(self._ready_count))
        self.undo_button.setEnabled(not running)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(running)
        self.progress.setVisible(running)
        self._selection_changed()

    def _selection_changed(self):
        self._remove.setEnabled(self._thread is None and self.table.selectionModel().hasSelection())

    def _append_log(self, text):
        self.status.setText(text)

    def _refresh_presets(self, selected_name=""):
        self.preset_combo.clear()
        self.preset_combo.addItem("Regelsatz auswählen …")
        try:
            presets = self._preset_store.load()
        except (OSError, ValueError) as exc:
            self.status.setText(f"Regelsätze konnten nicht geladen werden: {exc}")
            return
        for preset in sorted(presets.values(), key=lambda item: item.name.casefold()):
            self.preset_combo.addItem(preset.name, preset)
            if preset.name == selected_name:
                self.preset_combo.setCurrentIndex(self.preset_combo.count() - 1)

    def _load_preset(self, index):
        preset = self.preset_combo.itemData(index)
        if preset is not None:
            self.search.setText(preset.search)
            self.replacement.setText(preset.replacement)
            self.regex.setChecked(preset.regex)
            self.case_sensitive.setChecked(preset.case_sensitive)
            self.episode_offset.setValue(preset.episode_offset)

    def _save_preset(self):
        current = self.preset_combo.currentData()
        name, ok = QInputDialog.getText(self, "Regelsatz speichern", "Name des Regelsatzes",
                                        text=current.name if current is not None else "")
        if not ok:
            return
        try:
            preset = RenamePreset(name.strip(), self.search.text(), self.replacement.text(),
                                  self.regex.isChecked(), self.case_sensitive.isChecked(), self.episode_offset.value())
            compile_filename_substitution(preset.search, preset.replacement, regex=preset.regex,
                                          case_sensitive=preset.case_sensitive, episode_offset=preset.episode_offset)
            previous = self._preset_store.load().get(preset.name.casefold())
            if previous is not None and previous != preset:
                answer = QMessageBox.question(
                    self, "Regelsatz aktualisieren", f"„{previous.name}“ mit den aktuellen Feldern überschreiben?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            self._preset_store.save(preset, previous=previous)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Regelsatz konnte nicht gespeichert werden: {exc}")
            return
        self._refresh_presets(preset.name)
        self.status.setText(f"Regelsatz „{preset.name}“ gespeichert.")

    def _choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Dateien zum Umbenennen auswählen", "", "Alle Dateien (*)")
        self.add_files(paths)

    def add_files(self, paths):
        if self._thread is not None:
            return
        files = dict.fromkeys(row.source for row in self.model.rows)
        size = len(files)
        files.update(dict.fromkeys(Path(os.path.abspath(path)) for path in paths if path))
        if len(files) > size:
            self._set_files(files)

    def dragEnterEvent(self, event):
        if self._thread is None and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self._thread is None:
            self.add_files(url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile())
            event.acceptProposedAction()

    def _clear_files(self):
        self._set_files(())

    def _remove_selection(self):
        selected = {index.row() for index in self.table.selectionModel().selectedRows()}
        self._set_files(row.source for index, row in enumerate(self.model.rows) if index not in selected)

    def _set_files(self, sources):
        self._ready_count = 0
        self._has_results = False
        self.model.set_rows(RenameRow(path) for path in sources)
        self.status.setText(f"{len(self.model.rows)} Datei(en) in der Liste." if self.model.rows
                            else "Dateien hinzufügen oder hier ablegen.")
        self.set_utility_running(False)

    def _invalidate_preview(self):
        if self._has_results:
            self._set_files(row.source for row in self.model.rows)
        else:
            self.set_utility_running(self._thread is not None)

    def _preview(self):
        search, replacement = self.search.text(), self.replacement.text()
        regex, case_sensitive = self.regex.isChecked(), self.case_sensitive.isChecked()
        episode_offset = self.episode_offset.value()
        sources = tuple(row.source for row in self.model.rows)

        def work(should_stop, _progress):
            substitute = compile_filename_substitution(
                search, replacement, regex=regex, case_sensitive=case_sensitive, episode_offset=episode_offset,
            )
            return preview_general_rename(sources, substitute, should_stop=should_stop, allow_chain=bool(episode_offset))

        self._start_task("preview", "Vorschau wird berechnet …", work)

    def _apply(self):
        if self._thread is not None or not self._ready_count:
            return
        preview = self.model.rows
        count = self._ready_count
        answer = QMessageBox.question(
            self, "Dateien umbenennen", f"{count} vorbereitete Datei(en) umbenennen?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes and self.model.rows is preview:
            rows = tuple(preview)
            self._start_task("apply", "Dateien werden umbenannt …",
                             lambda stop, progress: self._apply_and_record(rows, stop, progress), total=count)

    def _apply_and_record(self, rows, stop, progress):
        results = _apply_rows(rows, stop, progress, capture_undo=True)
        completed = [row for row in results if row.status == "done"]
        entries = [row.undo_entry for row in completed if row.undo_entry is not None]
        try:
            self._history.append(entries)
        except (OSError, ValueError) as exc:
            return results, f" Rücknahmeprotokoll konnte nicht gespeichert werden: {exc}"
        unavailable = len(completed) - len(entries)
        return results, f" {unavailable} ohne bestätigten Dateinachweis für die Rücknahme." if unavailable else ""

    def _select_undo(self):
        if self._thread is not None:
            return
        try:
            batches = list(reversed(tuple(self._history.load().values())))
        except (OSError, ValueError) as exc:
            self.status.setText(f"Rücknahmeprotokoll konnte nicht geöffnet werden: {exc}")
            return
        choices = {
            f"{batch.created.replace('T', ' ')} · {len(batch.entries)} Datei(en) · "
            f"{batch.entries[0].renamed.name} · {batch.key[:8]}": batch
            for batch in batches if batch.entries
        }
        if not choices:
            self.status.setText("Keine protokollierte Umbenennung zur Rücknahme vorhanden.")
            return
        selected, ok = QInputDialog.getItem(self, "Umbenennung rückgängig machen", "Stapel wählen",
                                            list(choices), editable=False)
        if ok and selected in choices:
            batch = choices[selected]

            def preview(stop, _progress):
                return batch, preview_undo_rename(batch.entries, should_stop=stop)

            self._start_task("undo_preview", "Rücknahme wird geprüft …", preview)

    def _confirm_undo(self, batch, rows):
        if rows is None:
            self.status.setText("Rücknahme-Vorschau abgebrochen.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Vorschau der Rücknahme")
        dialog.resize(850, 360)
        layout = QVBoxLayout(dialog)
        table = QTableView(dialog)
        model = GeneralRenameTable(table)
        model.set_rows(rows)
        table.setModel(model)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        count = sum(row.status == "ready" for row in rows)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
        undo = buttons.addButton("Geeignete Dateien zurückbenennen", QDialogButtonBox.ButtonRole.AcceptRole)
        undo.setEnabled(bool(count))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if exec_owned_dialog(dialog) == QDialog.DialogCode.Accepted and count:
            self._start_task("undo", "Dateinamen werden wiederhergestellt …",
                             lambda stop, progress: self._undo_and_record(batch, rows, stop, progress), total=count)

    def _undo_and_record(self, batch, rows, stop, progress):
        results = _apply_rows(rows, stop, progress)
        restored = {planned.source: result.source for planned, result in zip(rows, results) if result.status == "done"}
        try:
            self._history.record_undo(batch, restored.values())
        except (OSError, ValueError) as exc:
            return results, restored, f" Rücknahmeprotokoll konnte nicht aktualisiert werden: {exc}"
        return results, restored, ""

    @owned_utility_start("_thread")
    def _start_task(self, kind, message, work, *, total=0):
        self._job_kind = kind
        self._ready_count = 0
        self.progress.setRange(0, total)
        self.progress.setValue(0)
        thread = _RenameTask(message, work)
        self._thread = thread
        thread.progress.connect(self.progress.setValue)
        thread.finished.connect(self._task_finished)
        self.status.setText(message)
        self.set_utility_running(True)
        try:
            start_utility_worker(self, thread)
        except Exception:
            if not thread.isRunning():
                thread.deleteLater()
            raise

    def _cancel(self):
        if self._thread is not None:
            self._thread.requestInterruption()
            self.stop_button.setEnabled(False)

    @pyqtSlot()
    def _task_finished(self):
        self._finish_task(self.sender())

    def _finish_task(self, thread):
        if thread is None or thread is not self._thread:
            return
        if thread.isRunning():
            QTimer.singleShot(10, lambda: self._finish_task(thread))
            return
        result, error = thread.result, thread.error
        self._thread = None
        thread.deleteLater()
        if result is None:
            self._set_files(row.source for row in self.model.rows)
            self.status.setText(error or "Vorschau abgebrochen.")
            return
        if self._job_kind == "undo_preview":
            self.set_utility_running(False)
            self._confirm_undo(*result)
            return
        history_note = ""
        if self._job_kind == "apply":
            result, history_note = result
        if self._job_kind == "undo":
            result, restored, history_note = result
            self._set_files(dict.fromkeys(restored.get(row.source, row.source) for row in self.model.rows))
            self.status.setText(f"{len(restored)} zurückbenannt · {len(result) - len(restored)} zur Prüfung."
                                + history_note)
            return
        self._has_results = True
        self.model.set_rows(result)
        counts = Counter(row.status for row in result)
        if self._job_kind == "preview":
            self._ready_count = counts["ready"]
            self.status.setText(f"{counts['ready']} bereit · {counts['conflict'] + counts['invalid']} prüfen · "
                                f"{counts['unmatched']} ohne Treffer · {counts['same']} bereits passend")
        else:
            self.status.setText(f"{counts['done']} umbenannt · {counts['failed']} Fehler · {counts['pending']} ausstehend"
                                + history_note)
        self.set_utility_running(False)
