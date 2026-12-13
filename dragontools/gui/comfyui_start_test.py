"""Run the configured ComfyUI readiness check outside the settings dialog thread."""
from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication, QMessageBox

from ..core.tool_paths import get_tool_paths
from ..worker.comfyui_runtime import configure_comfyui_runtime
from .qt_receiver_state import receiver_is_alive

_ACTIVE_TESTS = set()


def active_comfyui_start_tests():
    return tuple(_ACTIVE_TESTS)


class ComfyUIStartTest(QThread):
    def __init__(self, options):
        super().__init__(QApplication.instance())
        self.options = options
        self.messages = []
        self.cancelled = False

    @property
    def abort_requested(self):
        return self.cancelled

    def requestInterruption(self):
        self.cancelled = True
        super().requestInterruption()

    def log(self, message, _level="info"):
        self.messages.append(message)

    def run(self):
        try:
            configure_comfyui_runtime(self, get_tool_paths(), self.options)
        except Exception as exc:
            self.log(str(exc))


def start_comfyui_test(dialog, button):
    job = ComfyUIStartTest({
        "comfyui_auto_start": True,
        "comfyui_base_url": dialog.comfyui_base_url_edit.text().strip(),
        "comfyui_start_file": dialog.comfyui_start_file_edit.text().strip(),
        "comfyui_start_wait_seconds": dialog.comfyui_start_wait_spin.value(),
        "comfyui_model_profile": dialog.comfyui_model_profile_combo.currentData(),
        "comfyui_model_root": dialog.comfyui_model_root_edit.text().strip(),
        "comfyui_checkpoint": dialog.comfyui_checkpoint_edit.text().strip(),
        "comfyui_workflow_path": dialog.comfyui_workflow_path_edit.text().strip(),
        "comfyui_hdr_resolution_mode": dialog.comfyui_hdr_resolution_mode_combo.currentData(),
    })
    button.setEnabled(False)
    button.setText("ComfyUI wird geprüft …")
    _ACTIVE_TESTS.add(job)

    def finished():
        _ACTIVE_TESTS.discard(job)
        if not receiver_is_alive(dialog) or not receiver_is_alive(button):
            return
        button.setText("ComfyUI-Start testen")
        button.setEnabled(True)
        if job.cancelled:
            return
        api_ready = job.options.get("_comfyui_api_available")
        backend_ready = job.options.get("_comfyui_backend_ready")
        headline = ("ComfyUI und der gewählte HDR-Workflow sind bereit." if backend_ready else
                    "Die API ist erreichbar. Der HDR-Workflow benötigt weitere Einrichtung." if api_ready else
                    "Die ComfyUI-API war beim Test nicht erreichbar.")
        show = QMessageBox.information if backend_ready else QMessageBox.warning
        detail = job.options.get("_comfyui_model_error")
        messages = [headline, *job.messages]
        if detail and not any(detail in message for message in messages):
            messages.append(detail)
        show(dialog, "ComfyUI-Starttest", "\n\n".join(messages))

    dialog.finished.connect(job.requestInterruption)
    job.finished.connect(finished)
    job.finished.connect(job.deleteLater)
    job.start()
