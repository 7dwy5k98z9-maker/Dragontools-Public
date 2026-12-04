"""Browse persisted per-file run outcomes and export the displayed history."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHeaderView, QMessageBox,
    QPlainTextEdit, QTableView, QVBoxLayout,
)

from ..core.job_history import (
    export_job_history, history_conversion_label, history_has_failed, history_has_open_postprocess,
    history_move_label, history_retry_plan, load_job_history,
)
from .tool_diagnostics_dialog import show_tool_diagnostics_dialog
from .ui_helpers import install_persistent_window_geometry


_FIELDS = ("Start", "Datei", "Konvertierung", "Verschieben", "Dauer (s)")


class JobHistoryTable(QAbstractTableModel):
    def __init__(self, rows, parent):
        super().__init__(parent)
        self.rows = rows

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_FIELDS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _FIELDS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return row["input_path"]
        if role == Qt.ItemDataRole.DisplayRole:
            elapsed = (row.get("report") or {}).get("elapsed_s")
            return (
                str(row.get("started_at") or "").replace("T", " "),
                Path(row["input_path"]).name, history_conversion_label(row), history_move_label(row),
                f"{elapsed:.2f}" if isinstance(elapsed, (int, float)) else "",
            )[index.column()]
        return None


def _details(row):
    report, artifacts = row.get("report") or {}, row.get("artifacts") or {}
    lines = [row["input_path"]]
    for label, key in (("Ausgabe", "output_path"), ("Hinweis", "message"), ("Protokoll", "log_file")):
        if row.get(key):
            lines.append(f"{label}  {row[key]}")
    if report:
        lines += ["", f'{report.get("pipeline", "")} {report.get("container", "")}'.strip()]
        lines.extend(f"{phase}  {seconds:.2f} s" for phase, seconds in report.get("phases_s", {}).items())
        lines.extend(f"{tool}  {count} Start(s)" for tool, count in report.get("tools", {}).items())
        lines.append(
            f'Datei-SHA-Lesungen  {report.get("content_reads", 0)} ({report.get("content_bytes", 0)} Byte)  |  '
            f'Paket-SHA-Scans  {report.get("packet_scans", 0)}'
        )
    if "output_size" in artifacts or "size_before" in report:
        lines.append(f'Dateigröße  {report.get("size_before", "–")} → {artifacts.get("output_size", "–")} Byte')
    for item in artifacts.get("postprocess") or []:
        if isinstance(item, dict):
            lines.append(f'Nachbearbeitung  {item.get("kind", "")}  {item.get("status", "")}  {item.get("message", "")}')
    if plan := row.get("move_plan"):
        lines.append(f'Geplantes Verschieben  {plan.get("deadline") or plan.get("timing")}  {plan.get("target") or ""}')
    for move in row["moves"]:
        label = history_move_label({"moves": [move]})
        elapsed = move.get("elapsed_s")
        duration = f"  ({elapsed:g} s)" if elapsed is not None else ""
        lines.append(f'{label}  {move.get("finished_at") or move.get("started_at")}  {move.get("destination")}{duration}')
        if move.get("message"):
            lines.append(str(move["message"]))
    return "\n".join(lines)


class JobHistoryDialog(QDialog):
    def __init__(self, parent=None, *, root=None, requeue=None):
        super().__init__(parent)
        self.setWindowTitle("Auftragsverlauf")
        self.resize(980, 600)
        self.rows = load_job_history(root)
        self._requeue = requeue
        layout = QVBoxLayout(self)
        self.filter = QComboBox(self)
        self.filter.addItems(["Alle Aufträge", "Fehlgeschlagene Aufträge", "Nachbearbeitung offen"])
        layout.addWidget(self.filter)
        self.table = QTableView(self)
        self.model = JobHistoryTable(self.rows, self.table)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 2)
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        self.export = buttons.addButton("Exportieren …", QDialogButtonBox.ButtonRole.ActionRole)
        self.retry = buttons.addButton("Erneut einreihen …", QDialogButtonBox.ButtonRole.ActionRole)
        self.log_button = buttons.addButton("Protokoll anzeigen", QDialogButtonBox.ButtonRole.ActionRole)
        self.export.clicked.connect(self._export)
        self.retry.clicked.connect(self._retry)
        self.log_button.clicked.connect(self._show_log)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.selectionModel().currentRowChanged.connect(self._select)
        self.filter.currentIndexChanged.connect(self._filter_rows)
        self._filter_rows(0)
        install_persistent_window_geometry(self, "job_history")

    def _filter_rows(self, index):
        if index == 1:
            rows = [row for row in self.rows if history_has_failed(row)]
        elif index == 2:
            rows = [row for row in self.rows if history_has_open_postprocess(row)]
        else:
            rows = self.rows
        self.model.set_rows(rows)
        self.export.setEnabled(bool(rows))
        if rows:
            self.table.selectRow(0)
        else:
            self._select(QModelIndex(), QModelIndex())

    def _current_row(self):
        current = self.table.currentIndex()
        return self.model.rows[current.row()] if current.isValid() else {}

    def _select(self, current, previous):
        row = self._current_row()
        self.details.setPlainText(_details(row) if row else "Keine Aufträge für diese Auswahl.")
        self.retry.setEnabled(bool(self._requeue and row and history_retry_plan(row)))
        self.log_button.setEnabled(bool(self._log_path(row)))

    @staticmethod
    def _log_path(row):
        moves = row.get("moves") or []
        if moves and moves[-1].get("status") in {"error", "warn"} and moves[-1].get("log_file"):
            return moves[-1]["log_file"]
        return row.get("log_file") or (moves[-1].get("log_file") if moves else "")

    def _show_log(self):
        path = Path(self._log_path(self._current_row()))
        if path.suffix.casefold() not in {".log", ".txt"}:
            QMessageBox.information(self, "Protokoll", "Kein Textprotokoll gespeichert.")
            return
        try:
            limit = 512 * 1024
            with path.open("rb") as handle:
                size = handle.seek(0, 2)
                handle.seek(max(0, size - limit))
                content = handle.read(limit).decode("utf-8-sig", errors="replace")
            if size > limit:
                content = "Letzte 512 KiB des Protokolls\n\n" + content
        except OSError as exc:
            QMessageBox.warning(self, "Protokoll nicht verfügbar", str(exc))
            return
        show_tool_diagnostics_dialog(self, title=path.name, text=content)

    def _retry(self):
        row = self._current_row()
        plan = history_retry_plan(row)
        if plan is None or self._requeue is None:
            return
        settings = "Gespeichertes Encoderprofil und Dateivorgaben werden übernommen."
        if not row.get("encoder_profile"):
            settings = "Dateivorgaben werden übernommen. Für weitere Encoderwerte gelten die aktuellen Einstellungen."
        if QMessageBox.question(
            self, "Erneut einreihen",
            f"{Path(row['input_path']).name}\n\n{settings}\n"
            "Für globale Regeln und den Umgang mit dem Original gelten die aktuellen Einstellungen.\n\n"
            "Datei in die Warteschlange aufnehmen?",
            defaultButton=QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        result = self._requeue(plan)
        if result and result["added"]:
            self.accept()
        else:
            reason = "Der Konverter ist belegt oder konnte nicht geöffnet werden."
            if result and result["missing"]:
                reason = "Die ursprüngliche Datei wurde am gespeicherten Pfad nicht gefunden."
            elif result and result["duplicate"]:
                reason = "Die Datei befindet sich bereits in der Warteschlange."
            elif result and result["invalid"]:
                reason = "Die gespeicherte Datei ist keine unterstützte Videodatei."
            QMessageBox.information(self, "Erneut einreihen", reason)

    def _export(self):
        filename, selected = QFileDialog.getSaveFileName(
            self, "Auftragsverlauf exportieren", "DragonTools-Auftragsverlauf.csv", "CSV (*.csv);;JSON (*.json)",
        )
        if not filename:
            return
        path = Path(filename)
        suffix = ".json" if selected.startswith("JSON") else ".csv"
        if path.suffix.casefold() not in {".json", ".csv"}:
            path = path.with_suffix(suffix)
            if path.exists() and QMessageBox.question(
                    self, "Exportdatei ersetzen", f"{path.name} existiert bereits. Datei ersetzen?"
            ) != QMessageBox.StandardButton.Yes:
                return
        try:
            export_job_history(self.model.rows, path)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Export nicht möglich", str(exc))
