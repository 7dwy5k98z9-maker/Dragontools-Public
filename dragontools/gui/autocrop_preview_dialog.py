"""Display measured crop points and a proposed frame before encoding."""
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from ..worker.autocrop_preview import AutoCropPreviewWorker


class AutoCropPreviewDialog(QDialog):
    def __init__(self, path, *, tools, options, override, parent):
        super().__init__(parent)
        self.setWindowTitle(f"Auto-Crop-Vorschau · {Path(path).name}")
        self.resize(690, 530)
        self.status = QLabel("Messpunkte werden ausgewertet …", self)
        self.image = QLabel(self)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.hide()
        self.measurements = QPlainTextEdit(self)
        self.measurements.setReadOnly(True)
        self.measurements.setMaximumBlockCount(3000)
        self.close_button = QPushButton("Abbrechen", self)
        self.close_button.clicked.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (self.status, self.image, self.measurements, self.close_button):
            layout.addWidget(widget)
        self.worker = AutoCropPreviewWorker(path, tools=tools, options=options, override=override, parent=self)
        self.worker.log_line.connect(self.measurements.appendPlainText)
        self.worker.finished_with_result.connect(self._show_result)
        self.worker.finished.connect(self._finished)
        self._result_received = False
        self._close_requested = False

    def _show_result(self, result):
        self._result_received = True
        crop, width, height, offset, data = result
        label = f"Vorgeschlagener Beschnitt · {crop.as_filter()}" if crop else "Bild bleibt unbeschnitten."
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            if crop is not None:
                scale_x, scale_y = pixmap.width() / width, pixmap.height() / height
                painter = QPainter(pixmap)
                painter.setPen(QPen(QColor("#00e5c4"), 2))
                painter.drawRect(QRectF(crop.x * scale_x, crop.y * scale_y, crop.width * scale_x, crop.height * scale_y))
                painter.end()
            self.image.setPixmap(pixmap)
            self.image.show()
            label += f" · Bild bei {offset:.1f} s"
        self.status.setText(label)

    def reject(self):
        if self.worker.isRunning():
            self._close_requested = True
            self.status.setText("Messung wird abgebrochen …")
            self.close_button.setEnabled(False)
            self.worker.request_abort()
            return
        super().reject()

    def _finished(self):
        if self._close_requested:
            super().reject()
            return
        if not self._result_received:
            self.status.setText("Messung beendet. Einzelheiten stehen im Protokoll.")
        self.close_button.setText("Schließen")
