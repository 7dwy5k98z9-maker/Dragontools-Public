"""Build the ComfyUI mux command without executing or committing files."""
from __future__ import annotations

from .log_dispatch import dispatch_log, worker_verbose_log
from ..core.comfyui_hdr_resolution import HDR_PROCESSING_MODES


def comfyui_output_args(container, output_args):
    args = list(output_args)
    if str(container).lower() in {"mp4", "m4v", "mov"}:
        # Preserve AAC preroll in edit lists after restoring the HDR origin.
        position = args.index("-avoid_negative_ts")
        args[position + 1] = "disabled"
    return args


def build_comfyui_mux_command(ffmpeg, request, hdr_video, rendered, output_args, subtitle_args):
    plan = request.plan
    source_origin = getattr(rendered, "source_input_offset_s", None)
    copy_timestamps = []
    source_timestamp_args = []
    if source_origin is not None:
        copy_timestamps = ["-copyts"]
        source_timestamp_args = ["-itsoffset", f"{source_origin:.9f}"]
    offset = float(getattr(rendered, "video_offset_s", 0.0))
    video_input_args = ["-itsoffset", f"{offset:.9f}"] if offset else []
    return (
        [ffmpeg, "-y", "-loglevel", "error"]
        + copy_timestamps
        + list(getattr(plan, "audio_input_args", []) or [])
        + source_timestamp_args
        + ["-i", request.input_path]
        + video_input_args
        + ["-i", str(hdr_video), "-map", "1:v:0", "-c:v", "copy"]
        + list(plan.audio_args)
        + list(subtitle_args)
        + list(output_args)
        + [request.output_path]
    )


def log_comfyui_completion(log, rendered, backend_label):
    if log:
        vram = f", Peak-VRAM {rendered.peak_vram_bytes / 1024**3:.2f} GiB" if rendered.peak_vram_bytes else ""
        elapsed = f", {rendered.elapsed_s:.1f}s" if rendered.elapsed_s > 0 else ""
        dispatch_log(log, f"✅ {backend_label}: {rendered.frames} Frames verarbeitet{elapsed}{vram}.", "info")


def log_comfyui_geometry(worker, media, geometry, decode_args, encode_args):
    log = worker_verbose_log(worker)
    if geometry is None or not callable(log):
        return
    src, crop, process, out = ("×".join(map(str, size))
        for size in (geometry.source, geometry.cropped, geometry.processing, geometry.output))
    video = media.primary_video
    log(f"[SDR→HDR] {HDR_PROCESSING_MODES[geometry.mode]} · Quelle {src} · nach Crop {crop} · "
        f"KI {process} · Ausgabe {out} · DAR {geometry.display_aspect}")
    log(f"[SDR→HDR] SDR {video.color_primaries}/{video.color_transfer}/{video.color_space}/{media.color_range} "
        "→ RGB48LE → BT.2020/PQ, 10 Bit, Limited")
    log(f"[SDR→HDR] Pre-HDR {decode_args!r}")
    post = geometry.post_graph or ', '.join(geometry.post_filters) or 'RGB nach BT.2020/PQ YUV420P10LE'
    log(f"[SDR→HDR] Post-HDR {post}")
    log(f"[SDR→HDR] Encoderparameter {encode_args!r}")


def log_verified_comfyui_geometry(worker, rendered, fps):
    log = worker_verbose_log(worker)
    if not callable(log):
        return
    log(f"[SDR→HDR] Verifiziert · {rendered.frames} Bilder · {fps} fps · KI {rendered.model_elapsed_s:.2f} s "
        f"· Streaming {rendered.elapsed_s:.2f} s · KI-Raster {rendered.processing_size} "
        f"· PyTorch-Spitzenspeicher {rendered.peak_vram_bytes or 0} Bytes · Video-Encodes: 1 · Remux per Streamcopy")
