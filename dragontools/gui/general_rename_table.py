"""Table model for the independent rename queue."""
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt


_HEADERS = ("Dateiname", "Neuer Name", "Ordner", "Status")
_LABELS = {
    "pending": "Vorschau ausstehend",
    "unmatched": "Kein Treffer",
    "same": "Name bereits passend",
    "ready": "Bereit",
    "conflict": "Zielkonflikt",
    "invalid": "Prüfen",
    "failed": "Fehler",
    "done": "Umbenannt",
}


class GeneralRenameTable(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            status = _LABELS[row.status]
            if row.status in {"conflict", "invalid", "failed"} and row.detail:
                status += f" · {row.detail}"
            return (row.source.name, row.target.name if row.target else "", str(row.source.parent), status)[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return (str(row.source), str(row.target or ""), str(row.source.parent), row.detail)[index.column()]
        return None
