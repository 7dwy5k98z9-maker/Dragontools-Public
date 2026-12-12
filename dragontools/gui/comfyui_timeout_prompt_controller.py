"""Present modeless timeout questions exclusively on the Qt GUI thread."""
from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from ..core import comfyui_timeout_prompts as prompts


class ComfyUITimeoutPromptController(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._boxes: dict[prompts.TimeoutPrompt, QMessageBox] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._poll)
        prompts.register_presenter(self)
        self._timer.start()

    def _poll(self) -> None:
        pending = set(prompts.pending_requests())
        # Completed/failed/cancelled jobs must never leave a stale dialog behind.
        for item, box in list(self._boxes.items()):
            if item not in pending:
                self._boxes.pop(item, None)
                box.close()
                box.deleteLater()
        for item in pending:
            if item not in self._boxes:
                self._show(item)

    def _show(self, item: prompts.TimeoutPrompt) -> None:
        box = QMessageBox(self.parent())
        box.setWindowTitle("Zeitlimit für laufenden Auftrag")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setTextFormat(Qt.TextFormat.PlainText)
        duration = f"{item.idle_seconds / 60:.1f} Minuten"
        detail = (f"Seit {duration} wurde kein neuer Fortschritt erkannt." if item.kind == "inactivity"
                  else f"Das eingestellte Laufzeitlimit ist nach {duration} erreicht.")
        lines = [item.backend_label, detail, item.input_path, item.progress, "Diesen Auftrag jetzt abbrechen?"]
        box.setText("\n\n".join(line for line in lines if line))
        box.setInformativeText("Weiterlaufen setzt das Zeitlimit für diesen Schritt neu. "
                               "Bis zur Entscheidung läuft der Auftrag im Hintergrund weiter.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.button(QMessageBox.StandardButton.Yes).setText("Ja, abbrechen")
        box.button(QMessageBox.StandardButton.No).setText("Nein, weiterlaufen")
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setEscapeButton(QMessageBox.StandardButton.No)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.setModal(False)
        self._boxes[item] = box
        box.finished.connect(lambda result, item=item, box=box: self._finished(item, box, result))
        box.show()
        QApplication.alert(box)

    def _finished(self, item, box, result: int) -> None:
        if self._boxes.get(item) is not box:
            return
        self._boxes.pop(item, None)
        # Closing the dialog or pressing Escape is equivalent to No, never Yes.
        prompts.answer(item, abort=result == QMessageBox.StandardButton.Yes.value)
        box.deleteLater()
