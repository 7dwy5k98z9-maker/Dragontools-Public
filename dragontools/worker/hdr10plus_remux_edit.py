"""Stream-copy operations that edit existing dynamic HDR10+ metadata."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.disk_space import hdr_remux_workspace_bytes
from ..core.hdr10plus_profile_edit import (
    HDR10PLUS_REGENERATE, HDR10PLUS_REMOVE, HDR10PLUS_TO_B, hdr10plus_profile_b,
)
from ..core.settings_conversion import DEFAULT_HDR10PLUS_TARGET_NITS
from .hdr10plus_generator_client import generator_executable_available, hdr10plus_analysis_options
from .hdr_metadata_remux_contract import HDRMetadataRemuxResult, media_duration, validate_remux_paths
from .hdr_scan_recovery import HDRScanRecovery
from .mp4_default_flags import finalize_mp4_defaults
from .verification_control import require_running
from .worker_events import HDR_MUX, emit_file_phase


class HDR10PlusRemuxEditMixin:
    def edit_hdr10plus(self, input_path, output_path, *, action, encoder_options=None, replace_original=False):
        if action not in {HDR10PLUS_REMOVE, HDR10PLUS_TO_B, HDR10PLUS_REGENERATE}:
            raise ValueError(f"Unbekannte HDR10+-Aktion: {action}")
        require_running(worker=self.worker)
        input_path, output = Path(input_path), Path(output_path)
        validate_remux_paths(input_path, output, hdr10plus=True, dv81=False, replace_original=replace_original)
        receipt, source, video = self.inspect_source(input_path)
        _, has_dv81, _ = self.probe_source_hdr(input_path, video)
        self._require_edit_tools(action, has_dv81)
        source_bytes = receipt["identity"][2]
        self._check_workspace(output.parent, hdr_remux_workspace_bytes(source_bytes), minimum=source_bytes)
        with TemporaryDirectory(prefix=".dragontools-hdr-", dir=output.parent) as temp:
            directory = Path(temp)
            timestamps, raw = self._prepare_raw(input_path, output.parent, video, directory, source_bytes)
            rpu = self._extract_rpu(raw, directory / "original.rpu") if has_dv81 else None
            recovery = HDRScanRecovery(input_path, receipt, video["index"], self.tools.ffmpeg,
                                       worker=self.worker, log=self._log)
            metadata = self._edited_metadata(action, raw, len(timestamps), encoder_options, recovery)
            with recovery.after_scan():
                emit_file_phase(self.worker, input_path, HDR_MUX)
                clean = directory / "without-hdr10plus.hevc"
                if not self.hdr.remove_metadata(self._run_metadata_tool, input_hevc=raw, output_hevc=clean):
                    raise ValueError("HDR10+-Metadaten konnten nicht entfernt werden.")
                raw.unlink()
                stream = self._inject(directory, clean, metadata, None, metadata is not None)
                candidate = directory / output.name
                self._mux(input_path, candidate, stream, source, video, timestamps, directory)
                finalize_mp4_defaults(candidate, None, input_path=input_path)
                self._verify(candidate, source, timestamps, rpu, metadata, directory, without_hdrplus=metadata is None)
                self._publish_verified(candidate, output, input_path, receipt, replace_original)
        self._log(f"Metadaten geprüft und gespeichert: {output.name}", "info")
        return HDRMetadataRemuxResult(output, metadata is not None, has_dv81, media_duration(source))

    def _require_edit_tools(self, action, has_dv81):
        required = [(self.tools.mkvmerge, "mkvmerge"), (self.tools.hdr10plus_tool, "hdr10plus_tool")]
        if has_dv81:
            required.append((self.tools.dovi_tool, "dovi_tool"))
        if action == HDR10PLUS_REGENERATE:
            required.append((self.tools.hdr10plus_generator, "Dragon HDR10+ Generator"))
        missing = [name for path, name in required if not generator_executable_available(path)]
        if missing:
            raise RuntimeError(f"Für die HDR10+-Bearbeitung fehlen folgende Werkzeuge: {', '.join(missing)}.")

    def _edited_metadata(self, action, raw, frame_count, options, recovery):
        if action == HDR10PLUS_REMOVE:
            return None
        metadata = raw.with_name("metadata.json")
        if action == HDR10PLUS_REGENERATE:
            self._metadata(raw, metadata, False, frame_count, hdr10plus_analysis_options(options),
                           progress_path=recovery.source, recovery=recovery)
            return metadata
        self._extract_hdrplus_document(raw, metadata, frame_count)
        payload = json.loads(metadata.read_text(encoding="utf-8"))
        target_nits = (options or {}).get("hdr10plus_target_nits", DEFAULT_HDR10PLUS_TARGET_NITS)
        payload = hdr10plus_profile_b(payload, target_nits)
        metadata.write_text(json.dumps(payload), encoding="utf-8")
        self._log(f"HDR10+-Profil B aus vorhandenen Szenendaten abgeleitet ({target_nits} Nits).", "info")
        return metadata
