"""Validate actual video bytes before handing an external HDR result to the mux."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..core.comfyui_timing import positive_fps
from ..core.strict_numbers import positive_integer
from ..core.timeout_settings import get_comfyui_timeout_action, get_timeout
from .log_dispatch import dispatch_log
from .tool_runner import run_tool
from .worker_events import emit_file_phase


@dataclass(frozen=True, slots=True)
class VideoEvidence:
    success: bool
    message: str = ''
    video_offset_s: float = 0.0
    source_input_offset_s: float = 0.0
    source_audio_count: int = 0
    source_subtitle_count: int = 0


def _probe(tools, path, worker, log):
    command = [str(getattr(tools, 'ffprobe', '') or 'ffprobe'), '-v', 'error',
        '-show_streams', '-show_format', '-of', 'json', str(path)]
    output = _run_video_check(command, path, "FFprobe-Spurprüfung", worker, log)
    payload = json.loads(output)
    if not isinstance(payload, dict) or not isinstance(payload.get('streams'), list):
        raise ValueError('ffprobe liefert kein Streaminventar.')
    return payload


def _run_video_check(command, path, label, worker, log, *, stdout_line=None):
    timeout = get_timeout("comfyui_inactivity_timeout_s")
    result = run_tool(command, label=f"ComfyUI: {label}", timeout_s=timeout,
                      timeout_mode="inactivity", worker=worker, log=log, abort_on_request=True,
                      stdout_line=stdout_line,
                      timeout_action=get_comfyui_timeout_action())
    name = Path(path).name
    if result.aborted:
        raise ValueError(f"{label} abgebrochen ({name}).")
    if result.timed_out:
        raise ValueError(f"{label} ohne Fortschritt seit {timeout} s abgebrochen ({name}).")
    if result.returncode != 0:
        detail = str(result.stderr or "").strip().splitlines()
        raise ValueError(f"{label} fehlgeschlagen ({name}, Exitcode {result.returncode}). {' '.join(detail[-3:])}".strip())
    return result.stdout


def _check_decoded_frame_count(tools, path, stream, expected, worker, log, *, source_path, phase):
    # ffprobe -count_frames reports only at EOF. Use FFmpeg with live status
    # to keep the inactivity watchdog valid throughout a full video decode.
    command = [str(getattr(tools, "ffmpeg", "") or "ffmpeg"), "-nostdin", "-v", "error", "-xerror",
               "-stats_period", "2", "-progress", "pipe:1", "-nostats", "-i", str(path),
               "-map", f"0:{stream['index']}", "-fps_mode", "passthrough", "-f", "null", "-"]
    dispatch_log(log, f"ComfyUI: Dekodierte Bildzahl wird geprüft ({Path(path).name}).", "info")
    emit_file_phase(worker, source_path, phase, percent=0, total_frames=expected)
    last_percent = 0

    def report_progress(line):
        nonlocal last_percent
        key, _, value = line.partition("=")
        if key != "frame" or not value.strip().isdecimal():
            return
        frames = int(value)
        percent = min(99, frames * 100 // expected)
        if percent > last_percent:
            last_percent = percent
            emit_file_phase(worker, source_path, phase, percent=percent, frames=frames, total_frames=expected)

    output = _run_video_check(command, path, phase, worker, log, stdout_line=report_progress)
    fields = dict(line.partition("=")[::2] for line in output.splitlines() if "=" in line)
    if fields.get("progress") != "end" or "frame" not in fields:
        raise ValueError(f"Bildzahlprüfung ohne bestätigten Abschluss ({Path(path).name}).")
    count = positive_integer(fields["frame"].strip())
    if count != expected:
        raise ValueError(f"Bildzahlabweichung bei {Path(path).name}: {count} statt {expected} Frames.")
    emit_file_phase(worker, source_path, phase, percent=100, frames=count, total_frames=expected)


def _rate(stream, fps):
    actual = positive_fps(stream.get('avg_frame_rate')) or positive_fps(stream.get('r_frame_rate'))
    if actual is None or abs(float(actual - fps)) > 0.001:
        raise ValueError('Die tatsächliche Framerate stimmt nicht mit der CFR-Quelle überein.')


def _encoder_codec(encode_args):
    for pos, item in enumerate(encode_args[:-1]):
        if item in {'-c:v', '-codec:v'}:
            name = str(encode_args[pos + 1]).lower()
            if 'av1' in name: return 'av1'
            if '265' in name or 'hevc' in name: return 'hevc'
    raise ValueError('ComfyUI benötigt einen geplanten HEVC- oder AV1-Encoder.')


def _timestamp(value):
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError('Ungültiger Quellzeitstempel.')
    return parsed


def _validate_hdr_video(video, fps, encode_args, geometry=None):
    if video.get('codec_name') != _encoder_codec(encode_args):
        raise ValueError('Der tatsächliche Videocodec entspricht nicht dem Encoderplan.')
    if (video.get('color_primaries'), video.get('color_transfer'), video.get('color_space')) != ('bt2020', 'smpte2084', 'bt2020nc'):
        raise ValueError('ComfyUI-Ausgabe ist kein eindeutig getaggtes BT.2020/PQ-Video.')
    if not re.search(r'(?:p|p0)(?:10|12|16)(?:le|be)', str(video.get('pix_fmt') or '')):
        raise ValueError('ComfyUI-Ausgabe hat keine nachgewiesenen mindestens 10 Bit.')
    _rate(video, fps)
    if geometry is not None:
        _validate_hdr_geometry(video, geometry)


def _validate_hdr_geometry(video, geometry):
    size = (video.get("width"), video.get("height"))
    if size != geometry.output:
        raise ValueError(f"Tatsächliche HDR-Ausgabe {size} weicht von der geplanten Größe {geometry.output} ab.")
    if video.get("pix_fmt") != "yuv420p10le" or video.get("color_range") != "tv":
        raise ValueError("Die HDR-Ausgabe benötigt 10 Bit, YUV 4:2:0 und Limited Range.")
    sar = video.get("sample_aspect_ratio") or "1:1"
    if sar in ("N/A", "0:1"):
        sar = "1:1"
    display = Fraction(*size) * Fraction(sar.replace(":", "/"))
    if abs(display - geometry.display_aspect) > Fraction(1, 1000):
        raise ValueError(f"Seitenverhältnis abweichend: {display} statt {geometry.display_aspect}.")


def verify_comfyui_video(*, tools, worker, log, input_path, output_path, source_index, fps, frames, encode_args,
                        geometry=None, encoded_frames=None, confirm_frames_during_mux=False):
    try:
        output = _probe(tools, output_path, worker, log)
        streams = output['streams']
        if len(streams) != 1 or streams[0].get('codec_type') != 'video':
            raise ValueError('ComfyUI muss genau einen Video-Stream ohne Audio/Untertitel erzeugen.')
        video = streams[0]
        _validate_hdr_video(video, fps, encode_args, geometry)
        source = _probe(tools, input_path, worker, log)
        selected = [s for s in source['streams'] if s.get('index') == source_index and s.get('codec_type') == 'video']
        if len(selected) != 1:
            raise ValueError('Quellvideospur für die Bildzahlprüfung fehlt.')
        _rate(selected[0], fps)
        if encoded_frames is None and not confirm_frames_during_mux:
            _check_decoded_frame_count(tools, output_path, video, frames, worker, log,
                                       source_path=input_path, phase="HDR-Bildzahlprüfung")
            _check_decoded_frame_count(tools, input_path, selected[0], frames, worker, log,
                                       source_path=input_path, phase="Quellbildzahlprüfung")
        elif encoded_frames is not None and encoded_frames != frames:
            raise ValueError(f"HDR-Encoder meldet {encoded_frames} statt {frames} Frames.")
        source_start = _timestamp(source.get('format', {}).get('start_time', 0.0))
        video_start = _timestamp(selected[0].get('start_time', source_start))
        output_start = _timestamp(video.get('start_time', 0.0))
        return VideoEvidence(True, video_offset_s=video_start - source_start - output_start,
            source_input_offset_s=-source_start,
            source_audio_count=sum(s.get('codec_type') == 'audio' for s in source['streams']),
            source_subtitle_count=sum(s.get('codec_type') == 'subtitle' for s in source['streams']))
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        return VideoEvidence(False, message=str(exc))


def _planned_count(args, kind, all_count):
    disabled = '-an' if kind == 'audio' else '-sn'
    if disabled in args: return 0
    generic = '0:a' if kind == 'audio' else '0:s'
    selectors = [str(args[pos + 1]).rstrip('?') for pos, item in enumerate(args[:-1]) if item == '-map']
    return sum(all_count if selector == generic else 1 for selector in selectors)


def verify_comfyui_mux(*, tools, worker, log, output_path, container, fps, rendered, encode_args, audio_args,
                      subtitle_args, source_path=None, muxed_frames=None):
    try:
        payload = _probe(tools, output_path, worker, log)
        streams = payload['streams']
        videos = [s for s in streams if s.get('codec_type') == 'video']
        if len(videos) != 1:
            raise ValueError('Finaler ComfyUI-Mux enthält nicht genau ein Video.')
        _validate_hdr_video(videos[0], fps, encode_args, getattr(rendered, "geometry", None))
        actual_format = set(str(payload.get('format', {}).get('format_name') or '').split(','))
        expected_format = 'matroska' if container.lower() == 'mkv' else 'mov'
        if expected_format not in actual_format:
            raise ValueError('Tatsächlicher Ausgabecontainer entspricht nicht dem geplanten Ziel.')
        for kind, args, source_count in (
            ('audio', audio_args, getattr(rendered, 'source_audio_count', 0)),
            ('subtitle', subtitle_args, getattr(rendered, 'source_subtitle_count', 0)),
        ):
            if sum(s.get('codec_type') == kind for s in streams) != _planned_count(args, kind, source_count):
                raise ValueError(f'Finaler ComfyUI-Mux verletzt die geplante Anzahl {kind}.')
        if muxed_frames is None:
            _check_decoded_frame_count(tools, output_path, videos[0], rendered.frames, worker, log,
                                       source_path=source_path or output_path, phase="Mux-Bildzahlprüfung")
        elif muxed_frames != rendered.frames:
            raise ValueError(f"HDR-Mux meldet {muxed_frames} statt {rendered.frames} Frames.")
        return VideoEvidence(True)
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        return VideoEvidence(False, message=str(exc))


def validate_job_paths(input_path, output_path, manifest_path):
    from .hdr_metadata_file_ownership import metadata_output_conflicts_with_sources
    paths = [str(input_path), str(output_path), str(manifest_path), str(manifest_path) + '.cancel']
    if any(not p.strip() for p in paths):
        raise ValueError('Quelle, Ausgabe und Manifest müssen unterschiedliche Dateipfade besitzen.')
    for pos, path in enumerate(paths):
        if metadata_output_conflicts_with_sources(path, *paths[:pos]):
            raise ValueError('Path collision: Quelle, Ausgabe und Manifest müssen unterschiedliche Dateien sein.')
