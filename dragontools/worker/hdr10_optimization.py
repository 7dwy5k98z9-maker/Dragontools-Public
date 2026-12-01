"""Resolve the HDR10 optimization from the pixels delivered to libx265.

Metadata-only retagging and Dolby Vision RPU conversion are not color transforms.
The planner may assert normalized_to_pq only after planning a real transform.
The HEVC CPU argument builder currently always outputs yuv420p10le (Main10).
"""
from __future__ import annotations

from collections.abc import Mapping

from ..core.codec_utils import normalize_target_codec
from ..core.type_utils import _safe_bool
from .log_dispatch import dispatch_log


def _value(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, Mapping) else getattr(obj, key, default)


def _video(media_info):
    if isinstance(media_info, Mapping):
        return next((s for s in media_info.get('streams', [])
                     if s.get('codec_type') == 'video'), None)
    return getattr(media_info, 'primary_video', None)


def _norm(value):
    return str(value or '').strip().lower().translate(str.maketrans('', '', '-_. '))


def _is_unconverted_dv5(media_info, video) -> bool:
    profiles = [_value(media_info, key) for key in
                ('dv_profile_major', 'dv_profile', 'dolby_vision_profile')]
    profiles.extend(_value(item, 'dv_profile') for item in (_value(video, 'side_data_list', []) or []))
    return any(str(profile or '').split('.', 1)[0].strip() == '5' for profile in profiles)


def hdr10_optimization_enabled(options: dict) -> bool:
    """The encoder boundary needs both user policy and a resolved image contract."""
    return (_safe_bool(options.get('hdr10_opt', True), True)
            and options.get('_hdr10_opt_eligible') is True)


def prepare_hdr10_optimization(codec, options: dict, media_info=None, *,
                               normalized_to_pq: bool = False, log=None) -> dict:
    """Return job-owned options; never retain eligibility from a previous file.

    Eligibility concerns the output to x265: its fixed 10-bit 4:2:0 pixel format
    and either explicit BT.2020/PQ input or a confirmed real PQ conversion.
    Source bit depth need not be 10 if FFmpeg converts it to yuv420p10le.
    """
    resolved = dict(options)
    resolved['_hdr10_opt_eligible'] = False
    encoder = str(options.get('encoder') or 'cpu').strip().lower()
    if normalize_target_codec(codec) != 'h265' or encoder != 'cpu':
        reason = 'nur fuer CPU/libx265'
    elif not _safe_bool(options.get('hdr10_opt', True), True):
        reason = 'in den Encoder-Optionen deaktiviert'
    elif normalized_to_pq:
        resolved['_hdr10_opt_eligible'] = True
        reason = 'Bildkonvertierung nach BT.2020/PQ, 10 Bit 4:2:0'
    else:
        video = _video(media_info)
        # Prefer the selected stream over aggregate/container hints.
        transfer = _norm(_value(video, 'color_transfer') or _value(media_info, 'transfer_characteristics'))
        primaries = _norm(_value(video, 'color_primaries'))
        matrix = _norm(_value(video, 'color_space'))
        # MediaInfo ColorSpace can be a pixel-family label, separate from MatrixCoefficients.
        if matrix in {'', 'yuv', 'ycbcr'}:
            matrix = _norm(_value(media_info, 'matrix_coefficients'))
        if _is_unconverted_dv5(media_info, video):
            reason = 'Dolby Vision Profil 5 ohne bestaetigte Bildkonvertierung'
        elif transfer in {'aribstdb67', 'hlg'}:
            reason = 'HLG ohne bestaetigte Bildkonvertierung nach PQ'
        elif transfer not in {'smpte2084', 'pq', 'st2084'}:
            reason = 'PQ-Transferfunktion fehlt oder Quelle ist SDR'
        elif primaries not in {'bt2020', '2020'}:
            reason = 'BT.2020-Farbprimaerfarben fehlen'
        elif matrix not in {'bt2020nc', 'bt2020ncl', '2020ncl', 'bt2020nonconstant', 'bt2020nonconstantluminance'}:
            reason = 'BT.2020nc-Farbmatrix fehlt oder passt nicht'
        else:
            resolved['_hdr10_opt_eligible'] = True
            reason = 'BT.2020/PQ, 10 Bit 4:2:0'
    resolved['_hdr10_opt_reason'] = reason
    if log is not None and normalize_target_codec(codec) == 'h265' and encoder == 'cpu':
        state = 'aktiv (hdr10-opt=1)' if resolved['_hdr10_opt_eligible'] else 'nicht angewendet'
        dispatch_log(log, f'HDR10-Optimierung {state}: {reason}.', 'info')
    return resolved
