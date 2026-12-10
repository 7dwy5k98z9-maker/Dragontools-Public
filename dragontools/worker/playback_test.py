"""Produce comparable short HEVC/Dolby Vision samples by stream copy."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.hdr10plus_profile_edit import HDR10PLUS_REGENERATE, HDR10PLUS_REMOVE, HDR10PLUS_TO_B
from ..core.move_transaction import publish_staged_no_replace
from ..core.path_syntax import user_path_stem
from ..core.transaction_identity import move_path_receipt, receipt_matches
from .base_worker import BaseWorker
from .dv81_generation_service import HDRMetadataRemuxService
from .tool_runner import run_tool
from .verification_control import require_running


class PlaybackTestWorker(BaseWorker):
    def __init__(self, path, output_dir, tools, target_nits):
        super().__init__()
        self.path, self.output_dir = Path(path), Path(output_dir)
        self.tools, self.target_nits = tools, target_nits
        self.service = HDRMetadataRemuxService(tools=tools, logger=self._log, worker=self)

    def _log(self, message, level="info"):
        self.log_line.emit(str(message))

    def run(self):
        try:
            target = self._build_samples()
        except Exception as exc:
            if not self.abort_requested:
                self._log(f"Wiedergabetest fehlgeschlagen: {exc}", "error")
        else:
            self.finished_with_result.emit(str(target))

    def _build_samples(self):
        receipt, source, video = self.service.inspect_source(self.path)
        _, dv81, _ = self.service.probe_source_hdr(self.path, video)
        if not dv81:
            raise ValueError("Für diesen Wiedergabetest wird HEVC mit Dolby Vision 8.1 benötigt.")
        name = f"{user_path_stem(str(self.path))[:100]} - Wiedergabetest"
        target = self.output_dir / name
        if target.exists():
            raise FileExistsError(f"Der Testordner ist bereits vorhanden: {target}")
        with TemporaryDirectory(prefix=".dragontools-playback-", dir=self.output_dir) as folder:
            staging = Path(folder) / "clips"
            staging.mkdir()
            original = staging / "A - Metadaten wie Quelle.mkv"
            self._cut_clip(source, video, original)
            has_hdr = self._sample_has_hdr10plus(original)
            if has_hdr:
                self.service.edit_hdr10plus(original, staging / "B - Dolby Vision und HDR10.mkv", action=HDR10PLUS_REMOVE)
            action = HDR10PLUS_TO_B if has_hdr else HDR10PLUS_REGENERATE
            self.service.edit_hdr10plus(
                original, staging / "C - Dolby Vision und HDR10+ Profil B.mkv", action=action,
                encoder_options={"hdr10plus_profile": "B", "hdr10plus_target_nits": self.target_nits},
            )
            require_running(worker=self)
            if not receipt_matches(self.path, receipt):
                raise OSError("Die Quelle wurde während des Tests geändert.")
            publish_staged_no_replace(staging, target)
        return target

    def _sample_has_hdr10plus(self, original):
        _, _, video = self.service.inspect_source(original)
        has_hdr, has_dv, _ = self.service.probe_source_hdr(original, video)
        if not has_dv:
            raise ValueError("Dolby Vision 8.1 fehlt im durch Stream-Copy erstellten Ausschnitt.")
        return has_hdr

    def _cut_clip(self, source, video, output):
        tracks = [row for row in source["streams"] if row["codec_type"] == "audio"]
        default = next((row for row in tracks if row.get("disposition", {}).get("default")), tracks[0] if tracks else None)
        audio = ["-map", f"0:{default['index']}"] if default else []
        result = run_tool([
            self.tools.ffmpeg, "-nostdin", "-v", "error", "-n", "-i", self.path, "-t", "20",
            "-map", f"0:{video['index']}", *audio, "-map_chapters", "-1", "-c", "copy", output,
        ], label="Wiedergabetest zuschneiden", timeout_s=90, worker=self, abort_on_request=True)
        require_running(result, self)
        if not result.ok:
            raise RuntimeError(result.tail(4) or "Der Ausschnitt konnte nicht erstellt werden.")
