"""Modeless review of files parked after conflicting crop measurements."""
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..core.tool_paths import get_tool_paths
from ..worker.autocrop_preview import capture_autocrop_frame
from ..worker.base_worker import BaseWorker


class CropReviewFrames(BaseWorker):
    def __init__(self, path, review, parent):
        super().__init__(parent)
        self.path, self.review = path, review

    def _log(self, message, level="info"):
        self.log_line.emit(str(message))

    def run(self):
        tools = get_tool_paths()
        for rectangle, offsets in self.review.choices().items():
            if self.abort_requested:
                break
            data = capture_autocrop_frame(self, tools, self.path, offsets[0])
            self.finished_with_result.emit((rectangle, offsets, data))


class AutoCropReviewDialog(QDialog):
    def __init__(self, coordinator, parent):
        super().__init__(parent)
        self.setWindowTitle("Auto-Crop prüfen")
        self.resize(930, 460)
        self.coordinator = coordinator
        self.worker = None
        self.rows = {}
        self.review_path = None
        self.closing = False
        layout = QVBoxLayout(self)
        self.files = QListWidget(self)
        self.files.setMaximumHeight(120)
        self.files.currentRowChanged.connect(self._select)
        layout.addWidget(self.files)
        self.gallery = QWidget(self)
        self.frames = QHBoxLayout(self.gallery)
        self.frames.setAlignment(Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea(self)
        scroll.setWidget(self.gallery)
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        controls = QHBoxLayout()
        self.choices = QComboBox(self)
        controls.addWidget(self.choices, 1)
        approve = QPushButton("Freigeben", self)
        approve.clicked.connect(lambda: self._resolve(self.choices.currentData()))
        controls.addWidget(approve)
        skip = QPushButton("Datei überspringen", self)
        skip.clicked.connect(lambda: self._resolve("skip"))
        controls.addWidget(skip)
        layout.addLayout(controls)

    def sync(self):
        rows = dict(self.coordinator.pending_autocrop_reviews())
        if rows == self.rows:
            return
        was_empty = not self.rows
        before = self.review_path
        self.rows = rows
        self.files.blockSignals(True)
        self.files.clear()
        self.files.addItems([Path(path).name for path in rows])
        selected = tuple(rows).index(before) if before in rows else 0
        self.files.setCurrentRow(selected)
        self.files.blockSignals(False)
        self._select(selected)
        if not rows:
            self.hide()
        elif was_empty:
            self.show()

    def _select(self, row):
        paths = tuple(self.rows)
        path = paths[row] if 0 <= row < len(paths) else None
        if path == self.review_path:
            return
        self.review_path = path
        while self.frames.count():
            self.frames.takeAt(0).widget().deleteLater()
        self.choices.clear()
        if review := self.rows.get(path):
            for rect, offsets in review.choices().items():
                self.choices.addItem(f"{rect.as_filter()} · {len(offsets)} Prüfpunkt(e)", rect.as_filter())
            self.choices.addItem("Ohne Beschnitt", "none")
            self.choices.addItem("IMAX · Forced-Untertitel als MKV-Spur", "imax")
        if self.worker is not None:
            self.worker.request_abort()
        else:
            self._start_frames()

    def _start_frames(self):
        path = self.review_path
        if self.closing or path not in self.rows:
            return
        worker = self.worker = CropReviewFrames(path, self.rows[path], self)
        worker.finished_with_result.connect(lambda result: self._add_frame(worker, result))
        worker.finished.connect(self._frames_finished)
        worker.start()

    def _frames_finished(self):
        worker, self.worker = self.worker, None
        restart = worker.abort_requested or worker.path != self.review_path
        worker.deleteLater()
        if self.closing:
            self.deleteLater()
        elif restart:
            self._start_frames()

    def _add_frame(self, worker, result):
        if self.worker is not worker or worker.path != self.review_path or worker.abort_requested:
            return
        rect, offsets, data = result
        card = QWidget(self.gallery)
        layout = QVBoxLayout(card)
        image = QLabel("Vorschaubild nicht verfügbar", card)
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            pixmap = pixmap.scaledToWidth(285, Qt.TransformationMode.SmoothTransformation)
            sx, sy = pixmap.width() / worker.review.width, pixmap.height() / worker.review.height
            painter = QPainter(pixmap)
            painter.setPen(QPen(QColor("#00e5c4"), 2))
            painter.drawRect(QRectF(rect.x * sx, rect.y * sy, rect.width * sx, rect.height * sy))
            painter.end()
            image.setPixmap(pixmap)
        layout.addWidget(image)
        layout.addWidget(QLabel(f"{offsets[0]:.1f} s · {rect.width} × {rect.height} · {len(offsets)} Messung(en)", card))
        self.frames.addWidget(card)

    def _resolve(self, choice):
        if self.review_path and choice:
            self.coordinator.resolve_autocrop_review(self.review_path, choice)

    def dispose(self):
        self.closing = True
        self.hide()
        if self.worker is not None:
            self.worker.request_abort()
        else:
            self.deleteLater()
