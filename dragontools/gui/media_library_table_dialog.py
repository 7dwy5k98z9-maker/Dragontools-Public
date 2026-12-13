"""Table browser for the local DragonTools media library."""
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.media_library_table_editor import delete_library_row, library_rows, library_tables


class MediaLibraryTableDialog(QDialog):
    PAGE_SIZE = 200

    def __init__(self, parent, db_path):
        super().__init__(parent)
        self.db_path = db_path
        self.offset = 0
        self.deleted = False
        self.setWindowTitle("Mediathek-Tabellen bearbeiten")
        self.resize(1050, 620)
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.tables = QComboBox()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Eintrag suchen")
        self.query.setClearButtonEnabled(True)
        for table in library_tables(db_path):
            self.tables.addItem(table, (table, None))
            if table == "media_items":
                for label, kind in (("Filme", "movie"), ("Serien", "series"), ("Episoden", "episode")):
                    self.tables.addItem(f"{label} (media_items)", (table, kind))
        search = QPushButton("Suchen")
        controls.addWidget(self.tables)
        controls.addWidget(self.query, 1)
        controls.addWidget(search)
        root.addLayout(controls)
        self.table = QTableWidget()
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.previous = QPushButton("Zurück")
        self.next = QPushButton("Weiter")
        self.status = QLabel()
        self.remove = QPushButton("Eintrag löschen")
        close = QPushButton("Schließen")
        for button in (self.previous, self.next, self.status, self.remove, close):
            actions.addWidget(button)
        root.addLayout(actions)
        self.tables.currentIndexChanged.connect(self._search)
        search.clicked.connect(self._search)
        self.query.returnPressed.connect(self._search)
        self.previous.clicked.connect(lambda: self._page(-self.PAGE_SIZE))
        self.next.clicked.connect(lambda: self._page(self.PAGE_SIZE))
        self.table.itemSelectionChanged.connect(self._update_delete)
        self.remove.clicked.connect(self._delete)
        close.clicked.connect(self.accept)
        self._search()

    def _search(self):
        self.offset = 0
        self._load()

    def _page(self, delta):
        self.offset = max(0, self.offset + delta)
        self._load()

    def _load(self):
        self.table.clear()
        self.table.setRowCount(0)
        self.columns, self.keys, self.records = [], [], []
        current = self.tables.currentData()
        if current:
            table, kind = current
            try:
                self.columns, self.keys, self.records = library_rows(
                    self.db_path, table, self.query.text().strip(),
                    limit=self.PAGE_SIZE + 1, offset=self.offset, item_type=kind)
            except Exception as exc:
                QMessageBox.warning(self, "Tabelle laden", str(exc))
        self.next.setEnabled(len(self.records) > self.PAGE_SIZE)
        self.previous.setEnabled(self.offset > 0)
        self.records = self.records[:self.PAGE_SIZE]
        self.table.setColumnCount(len(self.columns))
        self.table.setHorizontalHeaderLabels(self.columns)
        self.table.setRowCount(len(self.records))
        for row, values in enumerate(self.records):
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem("" if value is None else str(value)))
        self.status.setText(f"{len(self.records)} Einträge · Seite {self.offset // self.PAGE_SIZE + 1}")
        self._update_delete()

    def _update_delete(self):
        current = self.tables.currentData()
        self.remove.setEnabled(bool(current and current[0] != "meta" and self.keys and
                                    self.table.selectionModel().selectedRows()))

    def _delete(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected or not self.remove.isEnabled():
            return
        record = self.records[selected[0].row()]
        table, _ = self.tables.currentData()
        values = dict(zip(self.columns, record))
        title = next((values.get(key) for key in ("title", "name", "path") if values.get(key)),
                     " / ".join(str(values[key]) for key in self.keys))
        if QMessageBox.question(self, "Eintrag löschen",
                                f"„{title}“ aus „{self.tables.currentText()}“ löschen?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_library_row(self.db_path, table, self.columns, self.keys, record)
        except Exception as exc:
            QMessageBox.warning(self, "Eintrag löschen", str(exc))
        else:
            self.deleted = True
        self._load()
