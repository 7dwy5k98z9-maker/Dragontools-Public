"""Use the normal DragonTools geometry to plan separate ComfyUI filter stages."""
from dataclasses import dataclass, replace
from fractions import Fraction

from ..core.comfyui_hdr_resolution import BALANCED, MAXIMUM, PERFORMANCE, hdr_processing_height, hdr_processing_mode
from .crop_geometry import parse_crop_filter


_PQ_TO_LINEAR = (
    "zscale=matrixin=gbr:primariesin=bt2020:transferin=smpte2084:rangein=full:"
    "matrix=gbr:primaries=bt2020:transfer=linear:range=full:npl=10000",
    "format=gbrpf32le",
)
_LINEAR_TO_HDR10 = (
    "zscale=matrixin=gbr:primariesin=bt2020:transferin=linear:rangein=full:"
    "matrix=bt2020nc:primaries=bt2020:transfer=smpte2084:range=limited:npl=10000:dither=error_diffusion",
    "format=yuv420p10le",
)


@dataclass(frozen=True, slots=True)
class ComfyHDRGeometry:
    mode: str
    source: tuple[int, int]
    cropped: tuple[int, int]
    processing: tuple[int, int]
    output: tuple[int, int]
    display_aspect: Fraction
    pre_scale: str | None
    post_filters: tuple[str, ...]
    post_graph: str | None = None


def _scale_to_height(size, height):
    width, source_height = size
    if source_height <= height:
        return size
    # FFmpeg scale=-2 rounds the proportional width to the nearest even integer.
    units = Fraction(width * height, 2 * source_height) + Fraction(1, 2)
    return min(width, max(2, 2 * int(units))), height


def _final_size(size, scale_mode):
    width, height = size
    if scale_mode == "1080p_fit":
        factor = min(Fraction(1), Fraction(1920, width), Fraction(1080, height))
        return tuple(max(2, 2 * int(dimension * factor / 2)) for dimension in size)
    heights = {"480p": 480, "720p": 720, "1080p": 1080, "4k": 2160}
    return _scale_to_height(size, heights[scale_mode]) if scale_mode in heights else size


def _sar(video):
    try:
        value = Fraction(str(getattr(video, "sample_aspect_ratio", None)).replace(":", "/"))
        return value if value > 0 else Fraction(1)
    except (ValueError, ZeroDivisionError):
        return Fraction(1)


def hdr_scale_filters(output_size):
    width, height = output_size
    resize = f"zscale=w={width}:h={height}:filter=lanczos"
    return (*_PQ_TO_LINEAR, resize, *_LINEAR_TO_HDR10)


def plan_hdr_text_overlay(plan, subtitle_filter, preserve_ass, crop):
    """Blend an SDR-white text layer over the resized video in linear light."""
    dst_width, dst_height = plan.output
    resize = f"zscale=w={dst_width}:h={dst_height}:filter=lanczos"
    hdr = (*_PQ_TO_LINEAR, resize) if plan.processing != plan.output else _PQ_TO_LINEAR
    canvas_width, canvas_height = plan.source if preserve_ass else plan.output
    canvas = [f"scale={canvas_width}:{canvas_height}", "format=rgba",
              "colorchannelmixer=rr=0:gg=0:bb=0:aa=0", f"{subtitle_filter}:alpha=1"]
    if preserve_ass:
        if crop:
            canvas.append(crop)
        canvas.append(f"scale={dst_width}:{dst_height}:flags=lanczos")
    # zscale's PQ conversion uses 10,000 nits as linear 1.0 here.
    # Mapping SDR white to 0.01 produces a 100-nit subtitle independently of the AI model.
    graph = ";".join((
        "[0:v]split[picture][canvas]",
        f"[picture]{','.join(hdr)}[hdr]",
        f"[canvas]{','.join(canvas)},format=gbrap16le,split[rgba][alpha]",
        "[rgba]format=gbrp16le,zscale=matrixin=gbr:rangein=full:primariesin=bt709:transferin=iec61966-2-1:"
        "matrix=gbr:range=full:primaries=bt2020:transfer=linear,format=gbrpf32le,"
        "colorchannelmixer=rr=0.01:gg=0.01:bb=0.01[subtitle]",
        "[alpha]alphaextract,scale=in_range=full:out_range=full,format=gbrpf32le[mask]",
        f"[hdr][subtitle][mask]maskedmerge,{','.join(_LINEAR_TO_HDR10)}[vout]",
    ))
    return replace(plan, post_graph=graph)


def plan_comfyui_geometry(video, geometry, scale_mode, options):
    mode = hdr_processing_mode(options)
    source = (getattr(video, "width", 0), getattr(video, "height", 0))
    if not all(source):
        if mode == PERFORMANCE:
            return None
        raise ValueError("Für die HDR-Verarbeitungsauflösung wird eine bekannte Quellgröße benötigt.")
    crop = parse_crop_filter(geometry.crop)
    cropped = (crop.width, crop.height) if crop is not None else source
    output = _final_size(cropped, str(scale_mode).strip().lower())
    if any(dimension % 2 for dimension in output):
        raise ValueError("HDR10-Ausgabe in 4:2:0 benötigt gerade Zielabmessungen.")
    processing = output
    pre_scale = geometry.scale
    if mode == MAXIMUM:
        processing, pre_scale = cropped, None
    elif mode == BALANCED:
        processing = _scale_to_height(cropped, hdr_processing_height(options.get("comfyui_hdr_resolution_height")))
        if any(working < final for working, final in zip(processing, output, strict=True)):
            processing = output
        pre_scale = f"scale={processing[0]}:{processing[1]}:flags=lanczos" if processing != cropped else None
    return ComfyHDRGeometry(mode, source, cropped, processing, output, Fraction(*cropped) * _sar(video), pre_scale,
                            hdr_scale_filters(output) if processing != output else ())
