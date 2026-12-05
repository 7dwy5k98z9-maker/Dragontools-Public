"""Cancellable simulator analysis across a snapshot of the selected files."""
from ..core.batch_preflight import build_batch_preflight_rows
from ..core.encoder_profile_override import file_override_may_enable_encoder_option
from ..core.file_override_normalization import is_move_only
from ..core.media_analyzer import analyze_source_media
from ..core.models import normalize_override_dict
from ..core.rules_preview import build_rules_preview
from .base_worker import BaseWorker
from .hdr10plus_generator_client import probe_generator_version
from .owned_probe import owned_audio_rate_probe
from .utility_media_analysis import analyze_owned_media


class BatchRuleTestWorker(BaseWorker):
    def __init__(self, files, options, preview_options, parent=None):
        super().__init__(parent)
        self.files = files
        self.options = options
        self.preview_options = preview_options
        self.rows = []
        self.error = ""

    def request_abort(self, mode="sofort"):
        # Owned subprocesses see the flag and stop in the worker thread.
        self.abort_type = "sofort"
        self.abort_requested = True

    def run(self):
        try:
            self.rows = build_batch_preflight_rows(
                self.files, **self.options, preview_builder=self._preview,
                preview_options=self._preview_options(),
                is_cancelled=lambda: self.abort_requested, on_progress=self.progress.emit,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            self.error = str(exc)

    def _preview_options(self):
        options = dict(self.preview_options)
        encoder_options = dict(options["default_encoder_options"])
        overrides = self.options["file_overrides"]
        requested = encoder_options.get("hdr10plus_generator_enabled") or any(
            normalize_override_dict(raw).get("generate_hdr10plus") is True
            or file_override_may_enable_encoder_option(raw, "hdr10plus_generator_enabled")
            for path in self.files if (raw := overrides.get(path))
        )
        if requested and not self.abort_requested:
            try:
                encoder_options["_hdr10plus_generator_available"] = probe_generator_version(
                    self.options["tools"], worker=self, log=self._log,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                self._log(f"HDR10+-Generator konnte für Preflight nicht geprüft werden: {exc}")
        options["default_encoder_options"] = encoder_options
        options["audio_rate_probe"] = owned_audio_rate_probe(self, getattr(self.options["tools"], "ffprobe", ""))
        return options

    def _preview(self, path, *, tools, **options):
        if is_move_only(options.get("file_override")):
            return build_rules_preview(path, tools=tools, **options)
        media = analyze_owned_media(path, tools, worker=self, analyzer=analyze_source_media)
        return build_rules_preview(path, tools=tools, media_info=media, **options)

    def _log(self, message, level="info"):
        self.log_line.emit(message)
