from __future__ import annotations

from dataclasses import dataclass

DEFAULT_TARGET_NITS = 400
KNEE_SCALE = 4095
ANCHOR_SCALE = 1023
CURVE_ORDER = 10


@dataclass(frozen=True, slots=True)
class ToneMappingCurve:
    knee_x: float
    knee_y: float
    bezier_anchors: tuple[float, ...]


def derive_tone_mapping_curve(
    *, peak_nits: float, p95_nits: float, target_nits: int,
) -> ToneMappingCurve:
    """Derive a linear toe and a smooth, monotone highlight shoulder for a scene.

    The curve uses linear-light coordinates as in ST 2094-40 section 8.7.
    Its knee depends on the scene's measured highlight distribution. The
    slope is matched at the quantized knee before quantizing the anchors.
    """
    if peak_nits <= target_nits:
        # With Kx = 1, the standard describes a purely linear mapping.
        return ToneMappingCurve(
            1.0, peak_nits / target_nits, tuple(i / CURVE_ORDER for i in range(1, CURVE_ORDER)),
        )

    knee_nits = min(target_nits * 0.5, max(target_nits * 0.25, p95_nits))
    kx = max(1, round(KNEE_SCALE * knee_nits / peak_nits)) / KNEE_SCALE
    # Reserve room for a gradual shoulder even when the source peak is many
    # times higher than the target. For ordinary scenes, preserve linear light
    # up to the knee with a physical gain of 1.
    maximum_slope = 0.8 * CURVE_ORDER
    max_ky = maximum_slope * kx / (1 + (maximum_slope - 1) * kx)
    ky = round(KNEE_SCALE * min(kx * peak_nits / target_nits, max_ky)) / KNEE_SCALE
    first_step = (ky / kx) * (1 - kx) / ((1 - ky) * CURVE_ORDER)

    # Positive, geometrically decreasing steps give a concave Bézier shoulder.
    # Solve their sum = 1 to fix the final control point at (1, 1).
    low, high = 0.0, 1.0
    for _ in range(25):
        middle = (low + high) / 2
        if first_step * sum(middle ** i for i in range(CURVE_ORDER)) < 1:
            low = middle
        else:
            high = middle
    ratio = (low + high) / 2
    anchors = tuple(first_step * sum(ratio ** j for j in range(i)) for i in range(1, CURVE_ORDER))
    return ToneMappingCurve(kx, ky, anchors)


__all__ = ["ToneMappingCurve", "derive_tone_mapping_curve"]
