"""Read-only queue previews using the converter's media and pipeline policy."""
from __future__ import annotations

from .base_worker import BaseWorker
from .owned_probe import owned_audio_rate_probe
from .utility_media_analysis import analyze_owned_media
from .hdr10plus_generator_client import probe_generator_version
from ..core.media_analyzer import analyze_source_media as analyze_media
from ..core.rules_preview import build_rules_preview


class QueuePipelinePreviewWorker(BaseWorker):
    """A serial batch; every external probe belongs to this cancellable worker."""

    def __init__(self, jobs, tools, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.tools = tools

    def _log(self, message, level="info"):
        self.log_line.emit(message)

    def run(self):
        generator_available = None
        audio_rate_probe = owned_audio_rate_probe(self, getattr(self.tools, "ffprobe", ""))
        for job in self.jobs:
            if self.abort_requested:
                break
            media_info = job.get("media_info")
            try:
                if media_info is None:
                    media_info = analyze_owned_media(
                        job["path"], self.tools, worker=self, analyzer=analyze_media,
                    )
                if getattr(media_info, "primary_video", None) is None:
                    raise RuntimeError("Keine verarbeitbare Videospur erkannt.")
                if not getattr(media_info, "ffmpeg_stream_indices_trusted", True):
                    raise RuntimeError("Keine verlässliche Spurzuordnung verfügbar.")
                options = dict(job["options"])
                if job["probe_generator"]:
                    if generator_available is None:
                        generator_available = self._generator_available()
                    options["hdr10plus_generator_available"] = generator_available
                    options["default_encoder_options"] = dict(options["default_encoder_options"])
                    options["default_encoder_options"]["_hdr10plus_generator_available"] = generator_available
                preview = build_rules_preview(
                    job["path"], tools=self.tools, media_info=media_info,
                    audio_rate_probe=audio_rate_probe, **options,
                )
                error = ""
            except Exception as exc:
                preview, error = {}, str(exc)
            if not self.abort_requested:
                self.finished_with_result.emit((job, media_info, preview, error))

    def _generator_available(self):
        return probe_generator_version(self.tools, worker=self, log=self._log)
