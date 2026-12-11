"""Run the encode crop planner and capture a source frame for the preview."""
from functools import partial
from types import SimpleNamespace

from ..core.media_analyzer import analyze_source_media
from .base_worker import BaseWorker
from .converter_detection import ConverterDetectionHelper
from .crop_geometry import parse_crop_filter
from .encode_geometry_plan import detect_encode_crop, detect_encode_imax
from .tool_runner import run_tool_bytes
from .utility_media_analysis import analyze_owned_media
from .verification_control import require_running


def capture_autocrop_frame(worker, tools, path, offset):
    result = run_tool_bytes([
        tools.ffmpeg, "-nostdin", "-v", "error", "-ss", str(offset), "-i", path,
        "-an", "-sn", "-frames:v", "1", "-vf", "scale=640:360:force_original_aspect_ratio=decrease,setsar=1",
        "-c:v", "png", "-f", "image2pipe", "-",
    ], worker=worker, label="Auto-Crop-Vorschaubild", abort_on_request=True, timeout_s=30)
    return result.stdout if result.ok else b""


class AutoCropPreviewWorker(BaseWorker):
    def __init__(self, path, *, tools, options, override, parent=None):
        super().__init__(parent)
        self.path, self.tools, self.options, self.override = path, tools, options, override
        self._samples = []
        self._logger = SimpleNamespace(info=self._log)

    def _log(self, message, level="info"):
        self.log_line.emit(str(message))

    log = _log

    def _remember_sample(self, offset, rectangle):
        if rectangle is not None:
            self._samples.append(offset)

    def _run_probe(self, cmd, timeout):
        if self.abort_requested:
            return SimpleNamespace(returncode=1, stderr="", stdout="")
        result = run_tool_bytes(cmd, worker=self, label="Auto-Crop-Probe", abort_on_request=True, timeout_s=timeout)
        return SimpleNamespace(
            returncode=result.returncode, stderr=result.stderr.decode("utf-8", errors="replace"),
            stdout=result.stdout.decode("utf-8", errors="replace"),
        )

    def _measure(self):
        media = analyze_owned_media(self.path, self.tools, worker=self, analyzer=analyze_source_media)
        if media.primary_video is None:
            raise ValueError("Keine Videospur für die Auto-Crop-Vorschau gefunden.")
        detection = ConverterDetectionHelper(self, probe_runner=self._run_probe, on_crop_sample=self._remember_sample)

        def duration_ms(_path):
            return int((media.duration_s or 0) * 1000)

        imax, width, height, duration = detect_encode_imax(
            self.path, media, self.override, self.options, detect_imax_auto=detection.detect_imax_auto,
            probe_duration_ms=duration_ms, log=self._log,
        )
        require_running(worker=self)
        crop = detect_encode_crop(
            self.path, "standard", self.options, imax=imax, src_width=width, src_height=height,
            detected_duration_s=duration, detect_crop=detection.detect_crop,
            probe_duration_ms=duration_ms, log=self._log, logger=self._logger,
        )
        require_running(worker=self)
        return parse_crop_filter(crop), width, height

    def _preview_frame(self, offset):
        return capture_autocrop_frame(self, self.tools, self.path, offset)

    def run(self):
        try:
            crop, width, height = self._measure()
            offset = self._samples[len(self._samples) // 2] if self._samples else None
            image = self._preview_frame(offset) if offset is not None else b""
        except Exception as exc:
            if not self.abort_requested:
                self._log(str(exc), "error")
            return
        if not self.abort_requested:
            self.finished_with_result.emit((crop, width, height, offset, image))
