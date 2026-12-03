"""Browse persisted per-file run outcomes and export the displayed history."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHeaderView, QMessageBox,
    QPlainTextEdit, QTableView, QVBoxLayout,
)

from ..core.job_history import export_job_history, history_conversion_label, history_move_label, load_job_history
from .ui_helpers import install_persistent_window_geometry


_FIELDS = ("Start", "Datei", "Konvertierung", "Verschieben", "Dauer (s)")


class JobHistoryTable(QAbstractTableModel):
    def __init__(self, rows, parent):
        super().__init__(parent)
        self.rows = rows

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
    def __init__(self, parent=None, *, root=None):
        super().__init__(parent)
        self.setWindowTitle("Auftragsverlauf")
        self.resize(980, 600)
        self.rows = load_job_history(root)
        layout = QVBoxLayout(self)
        table = QTableView(self)
        table.setModel(JobHistoryTable(self.rows, table))
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table, 2)
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        table.selectionModel().currentRowChanged.connect(self._select)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        export = buttons.addButton("Exportieren …", QDialogButtonBox.ButtonRole.ActionRole)
        export.setEnabled(bool(self.rows))
        export.clicked.connect(self._export)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if self.rows:
            table.selectRow(0)
        else:
            self.details.setPlainText("Es sind noch keine Aufträge gespeichert.")
        install_persistent_window_geometry(self, "job_history")

    def _select(self, current, previous):
        self.details.setPlainText(_details(self.rows[current.row()]) if current.isValid() else "")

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
            export_job_history(self.rows, path)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Export nicht möglich", str(exc))
