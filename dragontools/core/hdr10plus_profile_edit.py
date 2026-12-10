"""Derive a Profile-B reference curve from existing ST 2094-40 statistics."""
from copy import deepcopy
import re

from .hdr10plus_json_validation import validate_hdr10plus_json_payload

HDR10PLUS_REMOVE = "remove"
HDR10PLUS_TO_B = "profile_b"
HDR10PLUS_REGENERATE = "regenerate"


def require_hdr10plus_profile_b(version):
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", str(version or "").strip())
    if not match or tuple(map(int, match.groups())) < (0, 3, 0):
        raise ValueError(f"HDR10+-Profil B benötigt HDRPlusGenerator ab 0.3.0. Gefunden: {version or 'keine bestätigte Version'}.")


def _curve(peak, p95, target):
    # Quantized linear toe and a monotone, concave Bézier shoulder. The
    # standalone generator uses the same curve when creating Profile B.
    knee_scale, anchor_scale, order = 4095, 1023, 10
    if peak <= target:
        return {"KneePointX": knee_scale, "KneePointY": round(knee_scale * peak / target),
                "Anchors": [round(anchor_scale * i / order) for i in range(1, order)]}
    knee = min(target * .5, max(target * .25, p95))
    x = max(1, round(knee_scale * knee / peak)) / knee_scale
    y = round(knee_scale * min(x * peak / target, 8 * x / (1 + 7 * x))) / knee_scale
    step = (y / x) * (1 - x) / ((1 - y) * order)
    low, high = 0.0, 1.0
    for _ in range(25):
        ratio = (low + high) / 2
        if step * sum(ratio**i for i in range(order)) < 1:
            low = ratio
        else:
            high = ratio
    ratio = (low + high) / 2
    anchors = [round(anchor_scale * step * sum(ratio**j for j in range(i))) for i in range(1, order)]
    return {"KneePointX": round(x * knee_scale), "KneePointY": round(y * knee_scale), "Anchors": anchors}


def hdr10plus_profile_b(payload, target_nits):
    valid, reason = validate_hdr10plus_json_payload(payload)
    if not valid:
        raise ValueError(f"HDR10+-Szenenstatistik ungültig: {reason}")
    if not isinstance(target_nits, int) or isinstance(target_nits, bool) or not 1 <= target_nits <= 10_000:
        raise ValueError("Die Referenzhelligkeit muss zwischen 1 und 10.000 Nits liegen.")
    output = deepcopy(payload)
    header = output.get("JSONInfo")
    output["JSONInfo"] = {**(header if isinstance(header, dict) else {}), "HDR10plusProfile": "B"}
    curves = {}
    for frame in output["SceneInfo"]:
        luminance = frame.get("LuminanceParameters") or {}
        distribution = luminance.get("LuminanceDistributions") or {}
        percentiles = dict(zip(map(int, distribution.get("DistributionIndex", [])),
                               map(int, distribution.get("DistributionValues", []))))
        max_scl = luminance.get("MaxScl")
        if not max_scl or 95 not in percentiles:
            raise ValueError("HDR10+-Helligkeitsspitzen oder das 95. Perzentil fehlen. Bitte Bildanalyse neu starten.")
        peak, p95 = max(map(int, max_scl)) / 10, percentiles[95] / 10
        key = (peak, p95)
        if key not in curves:
            curves[key] = _curve(peak, p95, target_nits)
        frame["TargetedSystemDisplayMaximumLuminance"] = target_nits
        frame["BezierCurveData"] = curves[key]
    valid, reason = validate_hdr10plus_json_payload(output)
    if not valid:
        raise ValueError(f"HDR10+-Profil B konnte nicht abgeleitet werden: {reason}")
    return output
