"""Score explicit YCbCr interpretations without treating image statistics as metadata."""
from __future__ import annotations

from dataclasses import dataclass

from ..core.video_color import ColorSignal


_LUMA = {"bt470bg": (0.299, 0.114), "smpte170m": (0.299, 0.114), "bt709": (0.2126, 0.0722),
         "bt2020nc": (0.2627, 0.0593), "bt2020c": (0.2627, 0.0593)}
_CHROMATICITIES = {"bt709": ((.640, .330), (.300, .600), (.150, .060)),
    "bt470bg": ((.640, .330), (.290, .600), (.150, .060)),
    "smpte170m": ((.630, .340), (.310, .595), (.155, .070)),
    "bt2020": ((.708, .292), (.170, .797), (.131, .046))}


@dataclass(frozen=True, slots=True)
class ColorCandidateScore:
    label: str
    signal: ColorSignal
    score: float
    explanation: str
    reference_error: float | None = None
    reference_frames: int = 0


def meaningful_frame(np, frame, previous=None) -> bool:
    luma = frame[0]
    low, high = np.percentile(luma, (5, 95))
    if high < .10 or high - low < .047:
        return False
    # A nearby verification frame rejects cuts and obvious dissolves without
    # assuming film credits are always black or at a fixed timestamp.
    if previous is not None:
        delta = np.mean(np.abs(luma - previous[0]))
        if delta > .15:
            return False
    return True


def _to_linear(np, color, transfer):
    signal = np.clip(color, 0.0, 1.0)
    if transfer == "smpte2084":
        peak = signal ** (32.0 / 2523)
        return (np.maximum(peak - 3424 / 4096, 0) / (2413 / 128 - (2392 / 128) * peak)) ** (16384 / 2610)
    if transfer == "arib-std-b67":
        return np.where(signal <= .5, signal * signal / 3, (np.exp((signal - .55991073) / .17883277) + .28466892) / 12)
    if transfer in {"gamma22", "gamma28"}:
        return signal ** (2.2 if transfer == "gamma22" else 2.8)
    if transfer == "iec61966-2-1":
        return np.where(signal <= .04045, signal / 12.92, ((signal + .055) / 1.055) ** 2.4)
    return np.where(signal < .081, signal / 4.5, ((signal + .099) / 1.099) ** (1 / .45))


def _xyz_matrix(np, primaries):
    xy = np.array(_CHROMATICITIES[primaries]).T
    basis = np.vstack((xy[0] / xy[1], np.ones(3), (1 - xy.sum(axis=0)) / xy[1]))
    white = np.array([.3127 / .3290, 1, (1 - .3127 - .3290) / .3290])
    return basis * np.linalg.solve(basis, white)


def interpret(np, frame, signal):
    y, cb, cr = frame
    if signal.range == "tv":
        y, cb, cr = (y * 255 - 16) / 219, (cb * 255 - 128) / 224, (cr * 255 - 128) / 224
    else:
        cb, cr = cb - .5, cr - .5
    kr, kb = _LUMA[signal.matrix]
    kg = 1 - kr - kb
    if signal.matrix == "bt2020c":
        r = y + cr * np.where(cr <= 0, 1.7184, .9936)
        b = y + cb * np.where(cb <= 0, 1.9404, 1.5816)
        r_lin, y_lin, b_lin = _to_linear(np, np.stack((r, y, b)), signal.transfer)
        g_lin = (y_lin - kr * r_lin - kb * b_lin) / kg
        g = np.where(g_lin < .018, 4.5 * g_lin, 1.099 * np.maximum(g_lin, 0) ** .45 - .099)
    else:
        r, b = y + 2 * (1 - kr) * cr, y + 2 * (1 - kb) * cb
        g = (y - kr * r - kb * b) / kg
    return np.stack((r, g, b), axis=-1)


def _reference_rgb(np, rgb, signal):
    transform = np.linalg.solve(_xyz_matrix(np, "bt709"), _xyz_matrix(np, signal.primaries))
    return np.clip(_to_linear(np, rgb, signal.transfer) @ transform.T, 0, 1)


def reference_images(np, frames, signal):
    if signal.matrix not in _LUMA or signal.primaries not in _CHROMATICITIES:
        return [None] * len(frames)
    return [None if frame is None else _reference_rgb(np, interpret(np, frame, signal), signal) for frame in frames]


def score_candidate(np, label, signal, frames, reference, *, anime=False):
    clipping, saturation, rail, neutral, color_cast, exposure, skin, errors = [], [], [], [], [], [], [], []
    for frame, expected in zip(frames, reference, strict=True):
        rgb = interpret(np, frame, signal)
        clipping.append(np.mean((rgb < -.015) | (rgb > 1.015)))
        chroma = np.ptp(np.clip(rgb, 0, 1), axis=-1)
        saturation.append(np.mean(chroma > .86))
        rail.append(np.mean((rgb.mean(axis=-1) < -.025) | (rgb.mean(axis=-1) > 1.025)))
        exposure.append(np.percentile(rgb.mean(axis=-1), (5, 95)))
        # Low-chroma regions provide a weak cue about an overall chroma offset.
        near_neutral = chroma < .07
        neutral.append(float(np.mean(near_neutral)))
        color_cast.append(float(np.mean(chroma[near_neutral])) if np.any(near_neutral) else 0.0)
        if not anime:
            r, g, b = rgb.transpose(2, 0, 1)
            skin.append(float(np.mean((r > g) & (g > b) & (r - b > .12) & (r - b < .56) & (g > .20) & (g < .78))))
        if expected is not None:
            actual = _reference_rgb(np, rgb, signal)
            a, b = actual.mean(axis=-1).ravel(), expected.mean(axis=-1).ravel()
            if a.std() > .02 and b.std() > .02 and np.corrcoef(a, b)[0, 1] > .93:
                errors.append(float(np.mean(np.abs(actual - expected))))
    clip, sat, bad_rail = map(float, map(np.median, (clipping, saturation, rail)))
    error = float(np.median(errors)) if errors else None
    # A score is descriptive. Brighter or more saturated pictures get no bonus.
    score = 1 - min(1.0, 2 * clip + sat + 2 * bad_rail)
    if error is not None:
        score = .25 * score + .75 * max(0.0, 1 - 4 * error)
    low, high = np.median(exposure, axis=0)
    detail = (f"Clipping {clip:.3f}, Sättigungsgrenze {sat:.3f}, Bildhelligkeit P05/P95 {low:.3f}/{high:.3f}, "
              f"neutrale Bereiche {np.median(neutral):.3f}, Restchroma {np.median(color_cast):.3f}, "
              f"Streuung Clipping {np.std(clipping):.3f}")
    if skin:
        detail += f", mögliche Hauttöne {np.median(skin):.3f} (Diagnose)"
    if error is not None:
        detail += f", Referenzabweichung {error:.4f} bei {len(errors)} passenden Frames"
    return ColorCandidateScore(label, signal, round(score, 4), detail, error, len(errors))
