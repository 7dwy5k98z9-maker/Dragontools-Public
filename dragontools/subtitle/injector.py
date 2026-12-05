"""Subtitle injection: plan against inventories, mux, verify, publish."""

from __future__ import annotations
from ..worker.log_dispatch import dispatch_log
import json
import uuid
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from ..core.lang_codes import mkv_language_tags
from ..core.output_timestamps import build_output_timestamp_args
from ..core.timeout_settings import get_timeout
from ..core.tool_paths import get_tool_paths
from ..core.transaction_identity import receipt_matches
from ..worker.mp4_default_flags import finalize_mp4_defaults
from ..worker.output_probe import is_attached_picture
from ..worker.tool_runner import run_tool
from .tool_logging import log_tool_error as _log_tool_error
from .output_safety import (
    publish_subtitle_stage,
    reject_source_output,
    replace_subtitle_source,
    stopped,
    valid_stream_indices,
)
from .media_verification import build_injection_plan, verify_injection
from .matroska_tracks import parse_matroska_tracks, injection_track_options
from .sidecar_matcher import subtitle_filename_flags


_COVER_FORMATS = {
    "mjpeg": ("image/jpeg", ".jpg"),
    "png": ("image/png", ".png"),
    "bmp": ("image/bmp", ".bmp"),
    "gif": ("image/gif", ".gif"),
    "tiff": ("image/tiff", ".tiff"),
    "webp": ("image/webp", ".webp"),
}


def _staging_output(output):
    return output.with_name(
        f".{output.stem}.dragontools-{uuid.uuid4().hex}{output.suffix}"
    )


def _commit_staging(stage, output, *, overwrite):
    try:
        publish_subtitle_stage(stage, output, overwrite=overwrite)
    except FileExistsError:
        return False
    return True


def _ffprobe_for_ffmpeg(ffmpeg, ffprobe):
    if ffprobe:
        return str(ffprobe)
    path = Path(ffmpeg)
    return str(
        path.with_name("ffprobe.exe" if path.suffix.lower() == ".exe" else "ffprobe")
    )


def _probe_subtitle_count(video_path, *, ffprobe, logger=None, worker=None):
    try:
        result = run_tool(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "s",
                "-show_entries",
                "stream=index",
                "-of",
                "json",
                video_path,
            ],
            label="Subtitle-Injection ffprobe",
            timeout_s=30,
            worker=worker,
        )
        if result.returncode != 0 or stopped(result, worker):
            return None
        return len(valid_stream_indices(json.loads(result.stdout).get("streams")))
    except Exception as exc:
        _log_tool_error(logger, Path(ffprobe).name, None, exc=exc)
        return None


def _allowed_output(output, video_path, sub_path, *, overwrite, logger, source_receipt=None):
    if source_receipt is not None:
        if (
            output == Path(video_path)
            and source_receipt.get("kind") == "file"
            and receipt_matches(output, source_receipt)
            and not reject_source_output(output, sub_path)
        ):
            return True
        if logger:
            dispatch_log(logger, "❌ Die Originaldatei ist für das Ersetzen nicht eindeutig oder wurde geändert.")
        return False
    if reject_source_output(output, video_path, sub_path):
        if logger:
            dispatch_log(
                logger, "❌ Untertitel-Ausgabe darf keine Quelldatei ersetzen."
            )
        return False
    if (output.exists() or output.is_symlink()) and not overwrite:
        if logger:
            dispatch_log(logger, f"❌ Zieldatei existiert bereits: {output}")
        return False
    return True


def _mux_and_publish(
    command,
    output,
    stage,
    plan,
    *,
    ffprobe,
    worker,
    logger,
    overwrite,
    warning_ok=False,
    source_receipt=None,
    input_path=None,
):
    verified = False
    try:
        result = run_tool(
            command,
            label="Subtitle-Injection",
            timeout_s=get_timeout("subtitle_inject"),
            worker=worker,
            log=(lambda msg, _level="info": dispatch_log(logger, msg))
            if logger
            else None,
        )
        accepted = {0, 1} if warning_ok else {0}
        if result.returncode not in accepted or stopped(result, worker):
            raise ValueError("Untertitel-Mux fehlgeschlagen oder abgebrochen.")
        finalize_mp4_defaults(
            stage, getattr(plan, "contract", None), input_path=input_path,
            abort_check=lambda: stopped(worker=worker),
        )
        verify_injection(stage, plan, ffprobe=ffprobe, worker=worker, logger=logger)
        if stopped(result, worker):
            raise ValueError("Untertitel-Injection vor dem Speichern abgebrochen.")
        verified = True
        if source_receipt is not None:
            replace_subtitle_source(stage, output, source_receipt=source_receipt, worker=worker)
            if logger:
                dispatch_log(logger, f"Original nach Prüfung ersetzt: {output.name}")
        elif not _commit_staging(stage, output, overwrite=overwrite):
            raise FileExistsError(f"Ziel wurde zwischenzeitlich belegt: {output}")
        if result.returncode == 1 and logger:
            dispatch_log(
                logger,
                "⚠️ MKVToolNix meldete Warnungen; die Medienausgabe wurde geprüft.",
            )
        return True
    except Exception as exc:
        if verified:
            if logger:
                dispatch_log(
                    logger,
                    f"❌ Speichern fehlgeschlagen: {exc}. Geprüfte Ausgabe bleibt zur Wiederherstellung: {stage}",
                )
        else:
            stage.unlink(missing_ok=True)
            _log_tool_error(logger, Path(command[0]).name, None, exc=exc)
        return False


def _identify(mkvmerge, path, worker):
    result = run_tool(
        [mkvmerge, "-J", str(path)],
        label="Subtitle-Injection MKV-Inventar",
        timeout_s=60,
        worker=worker,
    )
    if result.returncode != 0 or stopped(result, worker):
        raise ValueError("MKVToolNix-Inventar fehlgeschlagen.")
    return parse_matroska_tracks(result.stdout)


def _injection_flags(sub_path, *, forced, default):
    flags = subtitle_filename_flags(sub_path)
    return (
        "forced" in flags if forced is None else bool(forced),
        "default" in flags if default is None else bool(default),
    )


def inject_with_mkvmerge(
    video_path,
    sub_path,
    output_path,
    language="de",
    forced=None,
    logger=None,
    mkvmerge="mkvmerge",
    worker=None,
    overwrite=False,
    title="Deutsch",
    ffprobe=None,
    *,
    default=None,
    source_receipt=None,
):
    output = Path(output_path)
    if not _allowed_output(
        output, video_path, sub_path, overwrite=overwrite, logger=logger, source_receipt=source_receipt,
    ):
        return False
    stage = _staging_output(output)
    probe = str(
        ffprobe
        or getattr(getattr(worker, "tools", None), "ffprobe", "")
        or get_tool_paths().ffprobe
    )
    forced, default = _injection_flags(sub_path, forced=forced, default=default)
    try:
        plan = build_injection_plan(
            video_path,
            sub_path,
            output_path=output,
            ffprobe=probe,
            language=language,
            forced=forced,
            title=title,
            default=default,
            worker=worker,
            logger=logger,
        )
        flags = injection_track_options(
            _identify(mkvmerge, video_path, worker), plan.source_streams, new_default=default,
        )
        extra = _identify(mkvmerge, sub_path, worker)
        if len(extra) != 1 or extra[0].get("type") != "subtitles":
            raise ValueError(
                "Zusatzdatei enthält nicht genau eine Matroska-Untertitelspur."
            )
        track_id = extra[0]["id"]
        cmd = [
            mkvmerge,
            "-o",
            str(stage),
            *flags,
            video_path,
            "--no-video",
            "--no-audio",
            "--no-buttons",
            "--no-attachments",
            "--no-chapters",
            "--no-global-tags",
            "--no-track-tags",
            "--subtitle-tracks",
            str(track_id),
            "--language",
            f"{track_id}:{mkv_language_tags(language)[0]}",
            "--track-name",
            f"{track_id}:{title}",
            "--default-track-flag",
            f"{track_id}:{'yes' if default else 'no'}",
            "--forced-display-flag",
            f"{track_id}:{'yes' if forced else 'no'}",
            sub_path,
        ]
    except Exception as exc:
        _log_tool_error(logger, Path(mkvmerge).name, None, exc=exc)
        return False
    return _mux_and_publish(
        cmd,
        output,
        stage,
        plan,
        ffprobe=probe,
        worker=worker,
        logger=logger,
        overwrite=overwrite,
        warning_ok=True,
        source_receipt=source_receipt,
        input_path=video_path,
    )


def _source_dispositions(plan, *, new_default=False):
    args = []
    for kind, letter in [("audio", "a"), ("subtitle", "s")]:
        rows = [row for row in plan.source_streams if row["codec_type"] == kind]
        if kind == "subtitle":
            rows = rows[: plan.new_subtitle_index]
        for index, row in enumerate(rows):
            flags = row.get("disposition") or {}
            if kind == "subtitle" and new_default:
                flags = dict(flags, default=False)
            disposition = (
                "+".join(key for key in ("default", "forced") if flags.get(key)) or "0"
            )
            args += [f"-disposition:{letter}:{index}", disposition]
            title = (row.get("tags") or {}).get("title")
            if title:
                args += [
                    f"-metadata:s:{letter}:{index}", f"title={title}",
                    f"-metadata:s:{letter}:{index}", f"handler_name={title}",
                ]
    return args


def _mkv_cover_options(video_path, covers, source_streams, directory, *, ffmpeg, worker):
    """Keep FFprobe's attached pictures as Matroska attachments during stream copy."""
    attachment_count = sum(row["codec_type"] == "attachment" for row in source_streams)
    options = []
    for ordinal, cover in enumerate(covers, start=attachment_count):
        index = cover["index"]
        tags = cover.get("tags") or {}
        default_mime, extension = _COVER_FORMATS.get(cover.get("codec_name"), ("", ""))
        mime = tags.get("mimetype") or default_mime
        if not mime.casefold().startswith("image/"):
            raise ValueError(f"Coverbild in Spur {index} hat keinen unterstützten Bildtyp.")
        name = tags.get("filename") or f"cover{extension}"
        image = directory / f"cover-{ordinal}.bin"
        result = run_tool(
            [ffmpeg, "-v", "error", "-n", "-nostdin", "-i", video_path,
             "-map", f"0:{index}", "-c", "copy", "-frames:v", "1", "-f", "data", str(image)],
            label="Untertitel-Injection Coverbild",
            timeout_s=30,
            worker=worker,
        )
        if result.returncode != 0 or stopped(result, worker) or not image.is_file() or image.stat().st_size == 0:
            raise ValueError(f"Coverbild in Spur {index} konnte nicht als Anhang übernommen werden.")
        options += [
            "-map", f"-0:{index}",
            "-attach", str(image),
            f"-metadata:s:t:{ordinal}", f"filename={name}",
            f"-metadata:s:t:{ordinal}", f"mimetype={mime}",
        ]
    return options


def inject_with_ffmpeg(
    video_path,
    sub_path,
    output_path,
    language="de",
    ffmpeg="ffmpeg",
    logger=None,
    subtitle_codec=None,
    map_existing_subtitles=True,
    worker=None,
    overwrite=False,
    forced=None,
    ffprobe=None,
    existing_subtitle_count=None,
    title="Deutsch",
    *,
    default=None,
    source_receipt=None,
):
    output = Path(output_path)
    if not _allowed_output(
        output, video_path, sub_path, overwrite=overwrite, logger=logger, source_receipt=source_receipt,
    ):
        return False
    probe = _ffprobe_for_ffmpeg(ffmpeg, ffprobe)
    forced, default = _injection_flags(sub_path, forced=forced, default=default)
    if map_existing_subtitles and existing_subtitle_count is None:
        existing_subtitle_count = _probe_subtitle_count(
            video_path, ffprobe=probe, logger=logger, worker=worker
        )
        if existing_subtitle_count is None:
            if logger:
                dispatch_log(
                    logger, "❌ Neuer Untertitel-Index ist nicht sicher bestimmbar."
                )
            return False
    try:
        plan = build_injection_plan(
            video_path,
            sub_path,
            output_path=output,
            ffprobe=probe,
            language=language,
            forced=forced,
            title=title,
            default=default,
            subtitle_codec=subtitle_codec,
            map_existing_subtitles=map_existing_subtitles,
            existing_subtitle_count=existing_subtitle_count,
            worker=worker,
            logger=logger,
        )
    except Exception as exc:
        _log_tool_error(logger, Path(probe).name, None, exc=exc)
        return False
    index = plan.new_subtitle_index
    stage = _staging_output(output)
    cmd = [ffmpeg, "-n", "-nostdin", "-i", video_path, "-i", sub_path]
    if map_existing_subtitles:
        cmd += ["-map", "0", "-map", "1:s:0", "-c", "copy"]
    else:
        cmd += [
            "-map",
            "0",
            "-map",
            "-0:s?",
            "-map",
            "1:s:0",
            "-map_metadata",
            "0",
            "-map_chapters",
            "0",
            "-c",
            "copy",
        ]
    if subtitle_codec:
        cmd += [f"-c:s:{index}", subtitle_codec]
    cmd += [
        *_source_dispositions(plan, new_default=default),
        f"-metadata:s:s:{index}",
        f"language={mkv_language_tags(language)[0]}",
        f"-metadata:s:s:{index}",
        f"title={title}",
        f"-metadata:s:s:{index}",
        f"handler_name={title}",
        f"-disposition:s:{index}",
        "+".join(flag for flag, enabled in (("default", default), ("forced", forced)) if enabled) or "0",
        *build_output_timestamp_args(output_path),
    ]
    covers = [row for row in plan.source_streams if is_attached_picture(row)]
    with ExitStack() as scratch:
        if covers and output.suffix.casefold() == ".mkv":
            try:
                directory = Path(scratch.enter_context(
                    TemporaryDirectory(prefix=".dragontools-cover-", dir=output.parent),
                ))
                cmd += _mkv_cover_options(
                    video_path, covers, plan.source_streams, directory, ffmpeg=ffmpeg, worker=worker,
                )
            except (OSError, ValueError) as exc:
                _log_tool_error(logger, Path(ffmpeg).name, None, exc=exc)
                return False
        return _mux_and_publish(
            [*cmd, str(stage)],
            output,
            stage,
            plan,
            ffprobe=probe,
            worker=worker,
            logger=logger,
            overwrite=overwrite,
            source_receipt=source_receipt,
            input_path=video_path,
        )
