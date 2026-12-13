"""Generate dynamic HDR metadata and verify its stream-copy remux."""

import json
import os
import re
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from filecmp import cmp
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.disk_space import check_hdr_workspace, hdr_remux_workspace_bytes
from ..core.hdr10plus_profile_edit import (
    HDR10PLUS_REGENERATE, HDR10PLUS_REMOVE, HDR10PLUS_TO_B, require_hdr10plus_profile_b,
)
from ..core.lang_codes import canonical_lang
from ..core.move_transaction import publish_staged_no_replace
from ..core.transaction_identity import move_path_receipt, receipt_matches
from ..core.video_rate_control import VideoRateControl
from ..core.windows_file_retry import retry_windows_file_operation
from .dv_rpu_service import DVRpuService
from .hdr10plus_remux_edit import HDR10PlusRemuxEditMixin
from .hdr_metadata_remux_contract import HDRMetadataRemuxResult, media_duration, validate_remux_paths
from .hdr10plus_bitstream_service import HDR10PlusBitstreamService
from .hdr10plus_generator_client import HDR10PlusGeneratorClient, generator_executable_available, hdr10plus_analysis_options
from .hdr_scan_recovery import HDRScanRecovery
from .log_dispatch import dispatch_log
from .mp4_default_flags import finalize_mp4_defaults, mp4_chapter_track_ids
from .tool_runner import run_tool
from .verification_control import require_running
from .worker_events import HDR_MUX, emit_file_phase


def _main_video(inventory):
    streams = [
        row for row in inventory["streams"]
        if row["codec_type"] == "video" and not row.get("disposition", {}).get("attached_pic")
    ]
    if len(streams) != 1:
        raise ValueError("Die HDR-Metadaten-Erzeugung benötigt genau eine Videospur.")
    return streams[0]


def _video_format(video):
    fields = tuple(video.get(key) for key in (
        "codec_name", "pix_fmt", "color_transfer", "color_primaries", "color_space",
        "color_range", "width", "height",
    ))
    sar = video.get("sample_aspect_ratio")
    # Matroska may make the square-pixel default explicit after a stream copy.
    return (*fields, "1:1" if sar in (None, "", "N/A", "0:1") else sar)


def _track_metadata(row):
    tags = row.get("tags", {})
    return (
        row["codec_type"], row.get("codec_name"), row.get("channels"),
        tuple(sorted(row.get("disposition", {}).items())),
        canonical_lang(tags.get("language")) or "und",
        tuple(tags.get(key, "") for key in ("title", "handler_name", "filename", "mimetype")),
    )


def _mkv_video_options(video):
    tags = video.get("tags", {})
    disposition = video.get("disposition", {})
    options = [
        "--language", f"0:{tags.get('language', 'und')}",
        "--track-name", f"0:{tags.get('title', '')}",
    ]
    for key, flag in (
        ("default", "default-track-flag"), ("forced", "forced-display-flag"),
        ("comment", "commentary-flag"),
        ("hearing_impaired", "hearing-impaired-flag"),
        ("visual_impaired", "visual-impaired-flag"),
        ("descriptions", "text-descriptions-flag"),
    ):
        options += [f"--{flag}", f"0:{int(bool(disposition.get(key, 0)))}"]
    # Matroska distinguishes absent, true (original) and false (dubbed).
    # Setting an absent original flag to false would introduce FFmpeg's dub flag.
    if disposition.get("original") or disposition.get("dub"):
        options += ["--original-flag", f"0:{int(bool(disposition.get('original', 0)))}"]
    sar = video.get("sample_aspect_ratio")
    if sar and sar != "N/A":
        # mkvmerge rounds the display width derived from a raw HEVC stream's
        # SAR. Explicit integer display dimensions preserve the exact ratio.
        ratio = Fraction(sar.replace(":", "/")) * Fraction(video["width"], video["height"])
        if ratio <= 0:
            raise ValueError("Die Videospur hat ein ungültiges Pixelseitenverhältnis.")
        factor = max(1, video["height"] // ratio.denominator)
        options += ["--display-dimensions", f"0:{ratio.numerator * factor}x{ratio.denominator * factor}"]
    return options


def _level6(side_data):
    mastering = next((row for row in side_data if row["side_data_type"] == "Mastering display metadata"), {})
    light = next((row for row in side_data if row["side_data_type"] == "Content light level metadata"), {})
    maximum = round(Fraction(mastering.get("max_luminance", "1000")))
    minimum = round(10000 * Fraction(mastering.get("min_luminance", "1/10000")))
    return dict(
        max_display_mastering_luminance=min(10000, max(1, maximum)),
        min_display_mastering_luminance=min(65535, max(0, minimum)),
        max_content_light_level=int(light.get("max_content", 0)),
        max_frame_average_light_level=int(light.get("max_average", 0)),
    )


def _dolby_vision_config(video):
    return next((row for row in video.get("side_data_list", [])
                 if row.get("side_data_type") == "DOVI configuration record"), {})


def _source_hdr_metadata(video, frames, known_hdr10plus):
    dovi = _dolby_vision_config(video)
    has_dv81 = dovi.get("dv_profile") == 8 and dovi.get("dv_bl_signal_compatibility_id") == 1
    side_data = [*video.get("side_data_list", []),
                 *(row for frame in frames for row in frame.get("side_data_list", []))]
    has_hdrplus = known_hdr10plus or any("2094-40" in row.get("side_data_type", "") for row in side_data)
    if (dovi or any("Dolby Vision" in row.get("side_data_type", "") for row in side_data)) and not has_dv81:
        raise ValueError("Die Datei enthält Dolby Vision außerhalb des unterstützten Profils 8.1.")
    return has_hdrplus, has_dv81, side_data


def _verify_preserved_inventory(source, output, *, expect_dv):
    before, after = _main_video(source), _main_video(output)
    if _video_format(before) != _video_format(after):
        raise ValueError("Metadaten-Remux hat das Videoformat verändert.")
    if _track_metadata(before) != _track_metadata(after):
        raise ValueError("Metadaten-Remux hat die Angaben der Videospur verändert.")
    before_tracks = [_track_metadata(row) for row in source["streams"] if row is not before]
    after_tracks = [_track_metadata(row) for row in output["streams"] if row is not after]
    if before_tracks != after_tracks:
        raise ValueError("Metadaten-Remux hat Begleitspuren verändert.")
    chapter_keys = ("start_time", "end_time", "tags")
    if (
        [tuple(row.get(key) for key in chapter_keys) for row in source.get("chapters", [])]
        != [tuple(row.get(key) for key in chapter_keys) for row in output.get("chapters", [])]
    ):
        raise ValueError("Metadaten-Remux hat Kapitel verändert.")
    dovi = _dolby_vision_config(after)
    if expect_dv:
        if dovi.get("dv_profile") != 8 or dovi.get("dv_bl_signal_compatibility_id") != 1:
            raise ValueError("Container meldet kein Dolby Vision 8.1.")
    elif dovi:
        raise ValueError("Der Container meldet unerwartete Dolby-Vision-Metadaten.")
    return after


def hdr_metadata_output_path(source, *, hdr10plus, dv81, hdrplus_edit=None):
    source = Path(source)
    if hdrplus_edit:
        suffix = {HDR10PLUS_REMOVE: "ohne_hdr10plus", HDR10PLUS_TO_B: "hdr10plus_B",
                  HDR10PLUS_REGENERATE: "hdr10plus_neu"}[hdrplus_edit]
        return source.with_stem(f"{source.stem}_{suffix}")
    tag = "_".join(label for enabled, label in ((hdr10plus, "hdr10plus"), (dv81, "dv81")) if enabled)
    return source.with_stem(f"{source.stem}_{tag}")


class HDRMetadataRemuxService(HDR10PlusRemuxEditMixin):
    def __init__(self, *, tools, logger, worker=None):
        self.tools = tools
        self.worker = worker
        self.logger = logger
        self.hdr = HDR10PlusBitstreamService(hdr10plus_tool_path=tools.hdr10plus_tool, log=self._log)
        self.rpu = DVRpuService(dovi_tool_path=tools.dovi_tool, log=self._log)

    def preflight(self, ctx):
        copies_hdrplus = getattr(ctx.analysis, "has_hdrplus", False) and (
            ctx.strip_only or (ctx.pipeline == "hdrplus" and ctx.effective_preserve_hdrplus)
        )
        required = [(self.tools.dovi_tool, "dovi_tool"), (self.tools.mkvmerge, "mkvmerge")]
        if copies_hdrplus or ctx.dv81_add_hdr10plus:
            required.append((self.tools.hdr10plus_tool, "hdr10plus_tool"))
        if not copies_hdrplus:
            required.append((self.tools.hdr10plus_generator, "Dragon HDR10+ Generator"))
        missing = [name for path, name in required if not generator_executable_available(path)]
        if missing:
            raise RuntimeError(f"Dolby Vision 8.1 benötigt folgende Werkzeuge: {', '.join(missing)}.")
        source_bytes = Path(ctx.input_path).stat().st_size
        target_mib = VideoRateControl.from_options(ctx.effective_encoder_options).size_mib
        base_bytes = target_mib * 1024**2 if target_mib and not ctx.strip_only else source_bytes
        self._check_workspace(Path(ctx.output_path).parent, base_bytes + hdr_remux_workspace_bytes(base_bytes))

    def apply(self, ctx):
        output = Path(ctx.output_path)
        result = self.remux(
            output, output, hdr10plus=ctx.dv81_add_hdr10plus, dv81=True,
            encoder_options=ctx.effective_encoder_options, replace_original=True,
            known_hdr10plus=ctx.pipeline_verified_hdr10plus or (
                ctx.strip_only and getattr(ctx.analysis, "has_hdrplus", False)
            ),
            expected_contract=ctx.expected_media_contract,
            progress_path=getattr(ctx, "input_path", None),
        )
        ctx.pipeline_verified_dolby_vision = result.has_dv81
        ctx.pipeline_verified_hdr10plus = result.has_hdr10plus
        ctx.pipeline_final_rpu_checked = result.output is not None
        ctx.pipeline_final_rpu_present = result.has_dv81
        ctx.pipeline_final_rpu_matches_injected = result.has_dv81 if result.output is not None else None
        if ctx.expected_media_contract is not None:
            ctx.expected_media_contract = replace(
                ctx.expected_media_contract, require_hdr=True, require_dolby_vision=True,
                expected_dolby_vision_profile=8, min_video_bit_depth=10,
                require_hdr10plus=ctx.expected_media_contract.require_hdr10plus or result.has_hdr10plus,
            )

    def remux(
        self, input_path, output_path, *, hdr10plus, dv81, encoder_options=None,
        replace_original=False, known_hdr10plus=False, expected_contract=None, progress_path=None,
    ) -> HDRMetadataRemuxResult:
        require_running(worker=self.worker)
        input_path, output = Path(input_path), Path(output_path)
        progress_path = progress_path or input_path
        validate_remux_paths(input_path, output, hdr10plus=hdr10plus, dv81=dv81, replace_original=replace_original)

        receipt, source, video = self.inspect_source(input_path)
        duration_s = media_duration(source)
        has_hdrplus, has_dv81, side_data = self.probe_source_hdr(input_path, video, known_hdr10plus)
        add_hdrplus = hdr10plus and not has_hdrplus
        add_dv = dv81 and not has_dv81
        if not (add_hdrplus or add_dv):
            self._log("Die gewählten Metadaten sind bereits vorhanden.", "info")
            return HDRMetadataRemuxResult(None, has_hdrplus, has_dv81, duration_s)

        required = [(self.tools.mkvmerge, "mkvmerge")]
        if has_hdrplus or add_hdrplus:
            required.append((self.tools.hdr10plus_tool, "hdr10plus_tool"))
        if has_dv81 or add_dv:
            required.append((self.tools.dovi_tool, "dovi_tool"))
        if not has_hdrplus:
            required.append((self.tools.hdr10plus_generator, "Dragon HDR10+ Generator"))
        missing = [name for path, name in required if not generator_executable_available(path)]
        if missing:
            raise RuntimeError(f"Für den Metadaten-Remux fehlen folgende Werkzeuge: {', '.join(missing)}.")

        source_bytes = receipt["identity"][2]
        self._check_workspace(output.parent, hdr_remux_workspace_bytes(source_bytes), minimum=source_bytes)
        with TemporaryDirectory(prefix=".dragontools-hdr-", dir=output.parent) as temp:
            directory = Path(temp)
            timestamps, raw = self._prepare_raw(input_path, output.parent, video, directory, source_bytes)
            metadata = directory / "metadata.json"
            recovery = HDRScanRecovery(
                input_path, receipt, video["index"], self.tools.ffmpeg, worker=self.worker, log=self._log,
            )
            profile = self._metadata(
                raw, metadata, has_hdrplus, len(timestamps),
                hdr10plus_analysis_options(encoder_options, include_profile=add_hdrplus),
                progress_path=progress_path, recovery=recovery,
            )
            with_hdrplus = has_hdrplus or add_hdrplus
            with recovery.after_scan():
                rpu = self._generate_rpu(directory, metadata, side_data, len(timestamps)) if add_dv else None
                expected_rpu = self._extract_rpu(raw, directory / "original.rpu") if has_dv81 else rpu
                emit_file_phase(self.worker, progress_path, HDR_MUX)
                stream = self._inject(directory, raw, metadata, rpu, add_hdrplus)
                candidate = directory / output.name
                self._mux(input_path, candidate, stream, source, video, timestamps, directory)
                finalize_mp4_defaults(candidate, expected_contract, input_path=input_path)
                self._verify(candidate, source, timestamps, expected_rpu, metadata if with_hdrplus else None, directory)

                self._publish_verified(candidate, output, input_path, receipt, replace_original)
        if with_hdrplus:
            action = "übernommen" if has_hdrplus else "erzeugt"
            self._log(f"HDR10+ Profil {profile} {action} und im Remux geprüft: {output.name}", "info")
        if has_dv81 or add_dv:
            action = "übernommen" if has_dv81 else "erzeugt"
            self._log(f"Dolby Vision 8.1 {action} und im Remux geprüft.", "info")
        self._log(f"Metadaten geprüft und gespeichert: {output.name}", "info")
        return HDRMetadataRemuxResult(output, with_hdrplus, has_dv81 or add_dv, duration_s)

    def inspect_source(self, input_path):
        receipt = move_path_receipt(input_path)
        if receipt["kind"] != "file":
            raise ValueError("Als Quelle ist eine reguläre Videodatei erforderlich.")
        source = self._inventory(input_path)
        video = _main_video(source)
        if _video_format(video)[:6] != ("hevc", "yuv420p10le", "smpte2084", "bt2020", "bt2020nc", "tv"):
            raise ValueError("Für die HDR-Bearbeitung wird HEVC Main 10 mit PQ, BT.2020 und Limited Range benötigt.")
        return receipt, source, video

    def probe_source_hdr(self, path, video, known_hdr10plus=False):
        frames = self._probe(path, "-select_streams", "V:0", "-read_intervals", "%+#12",
                             "-show_frames", "-show_entries", "frame=side_data_list").get("frames", [])
        return _source_hdr_metadata(video, frames, known_hdr10plus)

    def _prepare_raw(self, source, parent, video, directory, source_bytes):
        timestamps = self._timestamps(source, directory / "base.pts")
        raw = directory / "base.hevc"
        self._extract_video(source, video["index"], raw)
        video_bytes = raw.stat().st_size
        self._check_workspace(parent, hdr_remux_workspace_bytes(source_bytes, video_bytes) - video_bytes,
                              minimum=max(source_bytes, video_bytes))
        return timestamps, raw

    def _publish_verified(self, candidate, output, source, receipt, replace_original):
        def commit():
            require_running(worker=self.worker)
            if not receipt_matches(source, receipt):
                raise OSError("Die Quelle wurde während der HDR-Bearbeitung geändert.")
            if replace_original:
                os.replace(candidate, output)
            else:
                publish_staged_no_replace(candidate, output)

        retry_windows_file_operation(commit)

    def _check_workspace(self, directory, required, *, minimum=0):
        warning = check_hdr_workspace(directory, required, minimum=minimum)
        if warning:
            self._log(warning, "warn")

    def _log(self, message, level):
        dispatch_log(self.logger, message, level)

    def _run(self, cmd, label, *, allow_error=False, stdout_file=None, success_codes=(0,)):
        result = run_tool(
            cmd, label=label, worker=self.worker, log=self._log, abort_on_request=True,
            timeout_s=600, timeout_mode="inactivity", stdout_file=stdout_file,
        )
        require_running(result, self.worker)
        if result.returncode not in success_codes and not allow_error:
            raise RuntimeError(f"{label} fehlgeschlagen: {result.tail(6)}")
        return result

    def _run_metadata_tool(self, cmd, *, allow_error=False):
        return self._run(cmd, f"Dynamisches HDR · {cmd[1]}", allow_error=allow_error).returncode

    def _probe(self, path, *args):
        result = self._run([self.tools.ffprobe, "-v", "error", *args, "-of", "json", path], "HDR-Metadaten Medienprüfung")
        return json.loads(result.stdout)

    def _inventory(self, path):
        inventory = self._probe(path, "-show_streams", "-show_chapters", "-show_format")
        if path.suffix.casefold() == ".mp4" and inventory.get("chapters"):
            chapter_tracks = mp4_chapter_track_ids(path)
            inventory["streams"] = [
                row for row in inventory["streams"]
                if row["codec_type"] != "data" or int(row.get("id", "0"), 0) not in chapter_tracks
            ]
        return inventory

    def _timestamps(self, path, csv):
        with csv.open("wb") as target:
            self._run([
                self.tools.ffprobe, "-v", "error", "-select_streams", "V:0", "-show_packets",
                "-show_entries", "packet=pts_time", "-of", "csv=p=0", path,
            ], "HDR-Metadaten Videozeitstempel", stdout_file=target)
        with csv.open(encoding="utf-8") as lines:
            try:
                stamps = sorted(Decimal(line.split(",", 1)[0].strip()) for line in lines if line.strip())
            except InvalidOperation as exc:
                raise ValueError("Die fertige Videospur hat unlesbare Zeitstempel.") from exc
        if not stamps or stamps[0] < 0 or any(a >= b for a, b in zip(stamps, stamps[1:])):
            raise ValueError("Fehlende, negative oder doppelte Videozeitstempel.")
        return stamps

    def _extract_video(self, path, index, raw):
        self._run([
            self.tools.ffmpeg, "-nostdin", "-v", "error", "-n", "-i", path, "-map", f"0:{index}",
            "-c", "copy", "-bsf:v", "hevc_mp4toannexb", "-f", "hevc", raw,
        ], "HDR-Metadaten HEVC-Extraktion")

    def _metadata(self, raw, metadata, has_hdrplus, frame_count, options, *, progress_path, recovery):
        if has_hdrplus:
            self._log("Vorhandene HDR10+-Metadaten werden übernommen.", "info")
            return self._extract_hdrplus_document(raw, metadata, frame_count)
        else:
            client = HDR10PlusGeneratorClient(
                self.tools.hdr10plus_generator, worker=self.worker, log=self._log,
                ffmpeg_path=self.tools.ffmpeg, ffprobe_path=self.tools.ffprobe,
            )
            recovery.prepare(metadata, frame_count, options)
            if not recovery.restore(client):
                if options.get("profile") == "B":
                    version = client.probe_version()
                    require_running(version, self.worker)
                    require_hdr10plus_profile_b(version.version if version.success else "")
                result = client.analyze(raw, metadata, progress_path=progress_path,
                                        expected_frames=frame_count, **options)
                if not result.success:
                    raise ValueError(f"HDR10+-Bildanalyse fehlgeschlagen: {result.message or result.error}")
                recovery.version = result.version
        payload = json.loads(metadata.read_text(encoding="utf-8"))
        if len(payload["SceneInfo"]) != frame_count:
            raise ValueError("HDR10+-Metadaten decken nicht alle HEVC-Bilder ab.")
        return (payload.get("JSONInfo") or {}).get("HDR10plusProfile", "?")

    def _extract_hdrplus_document(self, raw, metadata, frame_count):
        if not self.hdr.extract_metadata(self._run_metadata_tool, source_stream=raw, output_json=metadata):
            raise ValueError("Vorhandene HDR10+-Metadaten konnten nicht gelesen werden.")
        payload = json.loads(metadata.read_text(encoding="utf-8"))
        if len(payload["SceneInfo"]) != frame_count:
            raise ValueError("HDR10+-Metadaten decken nicht alle HEVC-Bilder ab.")
        return (payload.get("JSONInfo") or {}).get("HDR10plusProfile", "?")

    def _generate_rpu(self, directory, metadata, side_data, frame_count):
        config = directory / "dv81.json"
        config.write_text(json.dumps({"cm_version": "V40", "level6": _level6(side_data)}), encoding="utf-8")
        rpu = directory / "generated.rpu"
        self._run([
            self.tools.dovi_tool, "generate", "-p", "8.1", "-j", config,
            "--hdr10plus-json", metadata, "-o", rpu,
        ], "Dolby Vision 8.1 RPU erzeugen")
        result = self._run([self.tools.dovi_tool, "info", "-s", rpu], "Dolby Vision RPU-Bildanzahl")
        count = re.search(r"(?im)^\s*Frames\s*:\s*(\d+)", result.stdout)
        if not count or int(count[1]) != frame_count:
            raise ValueError("Dolby-Vision-Metadaten decken nicht alle HEVC-Bilder ab.")
        return rpu

    def _inject(self, directory, raw, metadata, rpu, inject_hdrplus):
        if inject_hdrplus:
            hdr_hevc = directory / "hdrplus.hevc"
            if not self.hdr.inject_metadata(
                self._run_metadata_tool, input_hevc=raw, output_hevc=hdr_hevc, metadata_json=metadata,
            ):
                raise ValueError("HDR10+-Metadaten konnten nicht eingefügt werden.")
            raw.unlink()
            raw = hdr_hevc
        if rpu is None:
            return raw
        dv = directory / "dv81.hevc"
        if not self.rpu.inject_rpu(self._run_metadata_tool, input_hevc=raw, input_rpu=rpu, output_hevc=dv):
            raise ValueError("Dolby-Vision-RPU konnte nicht eingefügt werden.")
        raw.unlink()
        return dv

    def _extract_rpu(self, video, output_rpu):
        if not self.rpu.extract_rpu(self._run_metadata_tool, input_path=video, output_rpu=output_rpu) or not output_rpu.is_file():
            raise ValueError("Dolby-Vision-RPU konnte nicht extrahiert werden.")
        return output_rpu

    def _mux(self, source_path, candidate, stream, source, video, timestamps, directory):
        timecodes = directory / "timecodes.txt"
        with timecodes.open("w", encoding="ascii") as target:
            target.write("# timestamp format v2\n")
            target.writelines(f"{stamp * 1000:f}\n" for stamp in timestamps)
        if source_path.suffix.casefold() == ".mp4":
            wrapped = directory / "video.mkv"
            self._run([
                self.tools.mkvmerge, "-o", wrapped, "--timestamp-scale", "1000",
                "--timestamps", f"0:{timecodes}", *_mkv_video_options(video), stream,
            ], "HDR-Videospur vorbereiten", success_codes=(0, 1))
            stream.unlink()
            self._mux_mp4(source_path, candidate, wrapped, source, video)
            wrapped.unlink()
            return
        self._run([
            self.tools.mkvmerge, "-o", candidate, "--timestamps", f"0:{timecodes}",
            *_mkv_video_options(video),
            stream, "--no-video", source_path,
        ], "HDR-Metadaten MKV-Remux", success_codes=(0, 1))
        stream.unlink()

    def _mux_mp4(self, source_path, candidate, wrapped, source, video):
        maps = []
        metadata = []
        for index, row in enumerate(source["streams"]):
            source_stream = f"1:{row['index']}"
            maps += ["-map", "0:v:0" if row is video else source_stream]
            metadata += [f"-map_metadata:s:{index}", f"1:s:{row['index']}"]
        video_flags = "+".join(key for key, value in video.get("disposition", {}).items() if value) or "0"
        self._run([
            self.tools.ffmpeg, "-nostdin", "-v", "error", "-n", "-copyts", "-i", wrapped, "-i", source_path,
            *maps, "-map_metadata", "1", *metadata, "-map_chapters", "1", "-c", "copy",
            "-strict", "unofficial", "-tag:v:0", video["codec_tag_string"], "-disposition:v:0", video_flags,
            "-video_track_timescale", video["time_base"].split("/")[-1], "-avoid_negative_ts", "disabled",
            "-movflags", "+faststart", candidate,
        ], "HDR-Metadaten MP4-Remux")

    def _verify(self, candidate, source, timestamps, rpu, metadata, directory, *, without_hdrplus=False):
        after = _verify_preserved_inventory(source, self._inventory(candidate), expect_dv=rpu is not None)
        actual = self._timestamps(candidate, directory / "candidate.pts")
        if len(actual) != len(timestamps) or any(abs(a - b) > Decimal("0.001") for a, b in zip(actual, timestamps)):
            raise ValueError("Metadaten-Remux hat Videozeitstempel verändert.")
        hevc = candidate
        if (rpu is not None or metadata is not None or without_hdrplus) and candidate.suffix.casefold() == ".mp4":
            hevc = directory / "verified.hevc"
            self._extract_video(candidate, after["index"], hevc)
        if rpu is not None:
            extracted = self._extract_rpu(hevc, directory / "verified.rpu")
            if not cmp(rpu, extracted, shallow=False):
                raise ValueError("Dolby-Vision-RPU im fertigen Container weicht ab.")
        if metadata is not None and not self.hdr.verify_metadata(
            self._run_metadata_tool, source_stream=hevc, scratch_json=directory / "verified.json", expected_json=metadata,
        ):
            raise ValueError("HDR10+-Metadaten im fertigen Container weichen ab.")
        if without_hdrplus:
            result = self._run([
                self.tools.hdr10plus_tool, "extract", "-i", hevc, "-o", directory / "removed-check.json",
            ], "HDR10+ Entfernung prüfen", allow_error=True)
            if result.returncode != 1 or "file doesn't contain dynamic metadata" not in result.combined_output.lower():
                raise ValueError("Die Abwesenheit von HDR10+ konnte nicht bestätigt werden.")
