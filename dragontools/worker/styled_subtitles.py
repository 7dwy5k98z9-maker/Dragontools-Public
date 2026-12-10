"""Install styled subtitle tracks in an already muxed Matroska output."""

import os
from shutil import disk_usage
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.transaction_identity import move_path_receipt, receipt_matches
from ..core.windows_file_retry import retry_windows_file_operation
from ..rules.subtitle_ass_style import render_ass_style, should_style_srt
from ..rules.subtitle_rules import build_mp4_subtitle_storage_plan, compute_subtitle_plan
from ..subtitle.converter import srt_to_ass
from ..subtitle.injector import _mkv_cover_options
from ..subtitle.media_verification import SubtitleInjectionPlan, _subtitle, probe_streams, verify_injection
from ..subtitle.output_safety import stopped
from .media_contract_builder import _internal_subtitles
from .output_contract_tracks import compare_subtitle_tracks
from .output_probe import is_attached_picture
from .tool_runner import run_tool


class StyledSubtitleService:
    def __init__(self, *, tools, rules, worker=None):
        self.tools = tools
        self.rules = rules
        self.worker = worker

    def apply(self, ctx, override, externalized):
        if ctx.container != "mkv" or not any(
            should_style_srt(stream.codec, self.rules) for stream in ctx.analysis.subtitle_streams
        ):
            return 0
        selected = _internal_subtitles(
            ctx.analysis, override, ctx.container, ctx.strip_only, self.rules,
            subtitle_planner=compute_subtitle_plan, mp4_storage_planner=build_mp4_subtitle_storage_plan,
            externalized_subtitle_stream_indices=externalized,
            audio_plan=getattr(ctx, "audio_plan", None),
        )
        styled = [
            ordinal for ordinal, stream in enumerate(selected)
            if should_style_srt(stream.codec, self.rules)
        ]
        if not styled:
            return 0

        output = Path(ctx.output_path)
        receipt = move_path_receipt(output)
        if disk_usage(output.parent).free < output.stat().st_size:
            raise OSError("SRT → ASS: Zu wenig freier Speicher für die temporäre MKV-Ausgabe.")
        inventory = probe_streams(output, ffprobe=self.tools.ffprobe, worker=self.worker)
        subtitles = [row for row in inventory if row["codec_type"] == "subtitle"]
        contract = ctx.expected_media_contract
        differences = compare_subtitle_tracks(contract, subtitles)
        if differences:
            raise ValueError(f"SRT → ASS: {differences[0]}")

        style = render_ass_style(self.rules["srt_to_ass"])
        targets = [subtitles[ordinal]["index"] for ordinal in styled]
        with TemporaryDirectory(prefix=".dragontools-ass-", dir=output.parent) as temp:
            directory = Path(temp)
            verified_tracks = tuple(
                replace(_subtitle(row), codec="ass") if ordinal in styled else _subtitle(row)
                for ordinal, row in enumerate(subtitles)
            )
            plan = SubtitleInjectionPlan(
                tuple(inventory), replace(contract, subtitle_tracks=verified_tracks), len(subtitles),
            )
            replacement = self._mux(output, plan, targets, style, directory)
            verify_injection(replacement, plan, ffprobe=self.tools.ffprobe, worker=self.worker)

            def replace_verified_output():
                if stopped(None, self.worker) or not receipt_matches(output, receipt):
                    raise OSError("Die Ausgabe wurde vor der Übernahme der ASS-Spuren geändert oder der Auftrag abgebrochen.")
                os.replace(replacement, output)

            retry_windows_file_operation(replace_verified_output)
        ctx.expected_media_contract = replace(contract, subtitle_tracks=verified_tracks)
        return len(styled)

    def _checked(self, args, label):
        result = run_tool(
            [self.tools.ffmpeg, "-v", "error", "-n", "-nostdin", *args],
            timeout_s=3600, worker=self.worker, label=label,
        )
        if stopped(result, self.worker) or result.returncode:
            raise ValueError(f"{label} fehlgeschlagen: {result.tail(6)}")

    def _mux(self, output, plan, targets, style, directory):
        inventory = plan.source_streams
        inputs = ["-i", str(output)]
        maps = []
        covers = [row for row in inventory if is_attached_picture(row)]
        target_inputs = {}
        extract = ["-i", str(output)]
        subtitle_files = []
        for input_index, stream_index in enumerate(targets, start=1):
            srt = directory / f"{stream_index}.srt"
            ass = directory / f"{stream_index}.ass"
            extract += ["-map", f"0:{stream_index}", "-c:s", "srt", str(srt)]
            subtitle_files.append((srt, ass))
            inputs += ["-i", str(ass)]
            target_inputs[stream_index] = f"{input_index}:s:0"
        self._checked(extract, "SRT-Spuren extrahieren")
        for srt, ass in subtitle_files:
            srt_to_ass(srt, ass, style)

        # Map by the source order so existing relative subtitle ordinals are preserved.
        for row in inventory:
            index = row["index"]
            maps += ["-map", target_inputs.get(index, f"0:{index}")]
        covers_args = _mkv_cover_options(
            str(output), covers, inventory, directory, ffmpeg=self.tools.ffmpeg, worker=self.worker,
        )
        # Explicit metadata mapping disables FFmpeg's automatic stream-tag copying.
        # Map every retained stream's metadata, including the replaced streams.
        metadata = []
        retained = [row for row in inventory if not is_attached_picture(row)]
        for ordinal, row in enumerate(retained):
            disposition = "+".join(flag for flag, enabled in (row.get("disposition") or {}).items() if enabled)
            metadata += [
                f"-map_metadata:s:{ordinal}", f"0:s:{row['index']}",
                f"-disposition:{ordinal}", disposition or "0",
            ]
        stage = directory / "styled.mkv"
        self._checked([
            *inputs, *maps, *covers_args, "-map_metadata", "0", "-map_chapters", "0", "-c", "copy",
            *metadata, str(stage),
        ], "Formatierte ASS-Spuren muxen")
        return stage
