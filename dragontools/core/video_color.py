"""Per-stream color evidence and explicit SDR color-processing plans."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping


_ALIASES = {
    "rec709": "bt709", "rec2020": "bt2020", "bt2020nonconstant": "bt2020nc",
    "bt2020nonconstantluminance": "bt2020nc", "bt2020constant": "bt2020c",
    "bt2020constantluminance": "bt2020c", "bt2020ncl": "bt2020nc", "bt2020cl": "bt2020c",
    "pq": "smpte2084", "pqtransfer": "smpte2084", "hlg": "arib-std-b67",
    "aribstdb67": "arib-std-b67", "limited": "tv", "mpeg": "tv", "full": "pc", "jpeg": "pc",
    "bt601pal": "bt470bg", "bt601ntsc": "smpte170m", "smpte170m": "smpte170m",
    "bt202012": "bt2020-12", "bt202010": "bt2020-10", "iec6196621": "iec61966-2-1",
    "smpte2084": "smpte2084", "bt709": "bt709", "bt470bg": "bt470bg",
    "bt2020": "bt2020", "bt2020nc": "bt2020nc", "bt2020c": "bt2020c",
    "gamma22": "gamma22", "gamma28": "gamma28", "smpte240m": "smpte240m",
    "tv": "tv", "pc": "pc", "rgb": "gbr", "gbr": "gbr", "srgb": "iec61966-2-1",
}
_FIELDS = ("primaries", "transfer", "matrix", "range")
PQ_OR_HLG = {"smpte2084", "arib-std-b67"}


def canonical_color(value: object) -> str | None:
    text = "".join(c for c in str(value or "").casefold() if c.isalnum())
    if "smpte2084" in text:
        return "smpte2084"
    return _ALIASES.get(text)


@dataclass(frozen=True, slots=True)
class ColorSignal:
    primaries: str | None = None
    transfer: str | None = None
    matrix: str | None = None
    range: str | None = None

    @classmethod
    def from_values(cls, primaries=None, transfer=None, matrix=None, range=None):
        return cls(*(canonical_color(value) for value in (primaries, transfer, matrix, range)))

    @property
    def complete(self) -> bool:
        return all(getattr(self, name) for name in _FIELDS)

    def describes(self, other: ColorSignal) -> bool:
        return all(not getattr(self, name) or getattr(self, name) == getattr(other, name) for name in _FIELDS)

    def label(self) -> str:
        return "/".join(getattr(self, name) or "?" for name in _FIELDS)


BT709_LIMITED = ColorSignal("bt709", "bt709", "bt709", "tv")
HDR10_LIMITED = ColorSignal("bt2020", "smpte2084", "bt2020nc", "tv")
COLOR_PRESETS = {
    "pal": ("BT.601 PAL / BT.470BG", ColorSignal("bt470bg", "bt709", "bt470bg", "tv")),
    "ntsc": ("BT.601 NTSC / SMPTE 170M", ColorSignal("smpte170m", "smpte170m", "smpte170m", "tv")),
    "bt709": ("BT.709 · Limited", BT709_LIMITED),
    "bt709_full": ("BT.709 · Full", replace(BT709_LIMITED, range="pc")),
    "bt2020": ("BT.2020 SDR · Non-Constant", ColorSignal("bt2020", "bt2020-10", "bt2020nc", "tv")),
    "bt2020_cl": ("BT.2020 SDR · Constant", ColorSignal("bt2020", "bt2020-10", "bt2020c", "tv")),
}


@dataclass(frozen=True, slots=True)
class VideoColorEvidence:
    ffprobe: ColorSignal
    mediainfo: ColorSignal
    matroska: ColorSignal
    pix_fmt: str | None = None
    bit_depth: int | None = None
    chroma: str | None = None
    hdr_format: str | None = None
    mastering_display: tuple = ()
    max_cll: int | None = None
    max_fall: int | None = None
    dolby_vision: bool = False
    hdr10plus: bool = False
    mediainfo_original: ColorSignal = ColorSignal()

    @property
    def signals(self):
        return self.ffprobe, self.mediainfo, self.matroska, self.mediainfo_original

    def values(self, name):
        return {value for signal in self.signals if (value := getattr(signal, name))}

    @property
    def conflicts(self) -> tuple[str, ...]:
        return tuple(name for name in _FIELDS if len(self.values(name)) > 1)

    @property
    def agreed(self) -> ColorSignal:
        return ColorSignal(*(next(iter(values)) if len(values := self.values(name)) == 1 else None for name in _FIELDS))

    @property
    def state(self) -> str:
        signal = self.agreed
        if self.conflicts:
            return "widersprüchlich"
        if signal.complete:
            return "definiert"
        return "teilweise definiert" if signal != ColorSignal() else "fehlend"

    @property
    def hdr_evidence(self) -> bool:
        return bool(self.hdr_format or self.dolby_vision or self.hdr10plus or self.mastering_display
                    or (self.values("transfer") & PQ_OR_HLG))


def _positive_number(value):
    try:
        number = int(str(value).split()[0].replace(",", ""))
    except (ValueError, TypeError, IndexError):
        return None
    return number if number > 0 else None


def collect_color_evidence(mi: Mapping, fp: Mapping, *, pix_fmt, bit_depth, hdr_format, dolby_vision, hdr10plus):
    reported = ColorSignal.from_values(mi.get("colour_primaries") or mi.get("ColorPrimaries"),
        mi.get("transfer_characteristics") or mi.get("TransferCharacteristics"),
        mi.get("matrix_coefficients") or mi.get("MatrixCoefficients"), mi.get("colour_range") or mi.get("ColorRange"))
    probe = ColorSignal.from_values(fp.get("color_primaries"), fp.get("color_transfer"), fp.get("color_space"), fp.get("color_range"))
    matroska = mi.get("_mkv_color_signal") or ColorSignal()
    original = ColorSignal.from_values(mi.get("colour_primaries_Original"), mi.get("transfer_characteristics_Original"),
        mi.get("matrix_coefficients_Original"), mi.get("colour_range_Original"))
    mastering, max_cll, max_fall = (), None, None
    for data in fp.get("side_data_list", ()) or ():
        kind = str(data.get("side_data_type", "")).casefold()
        if "mastering display" in kind:
            mastering = tuple((key, str(value)) for key, value in data.items() if key != "side_data_type")
        if "content light" in kind:
            max_cll, max_fall = _positive_number(data.get("max_content")), _positive_number(data.get("max_average"))
    if not mastering:
        mastering = tuple((key, str(mi[key])) for key in ("MasteringDisplay_ColorPrimaries", "MasteringDisplay_Luminance") if mi.get(key))
    chroma = mi.get("ChromaSubsampling")
    if not chroma and pix_fmt:
        chroma = next((name for code, name in (("420", "4:2:0"), ("422", "4:2:2"), ("444", "4:4:4")) if code in pix_fmt), None)
        if chroma is None and pix_fmt in {"nv12", "p010le", "p016le"}:
            chroma = "4:2:0"
    return VideoColorEvidence(probe, reported, matroska, pix_fmt, bit_depth, chroma, hdr_format, mastering,
        max_cll or _positive_number(mi.get("MaxCLL")), max_fall or _positive_number(mi.get("MaxFALL")), dolby_vision, hdr10plus, original)


def primary_color_evidence(media) -> VideoColorEvidence | None:
    video = getattr(media, "primary_video", None)
    return getattr(video, "color_evidence", None)


def source_is_protected_hdr(media) -> bool:
    evidence = primary_color_evidence(media)
    return bool(getattr(media, "is_hdr", False) or getattr(media, "has_dv", False)
        or getattr(media, "has_hdrplus", False) or getattr(media, "has_hdr10plus", False)
        or (evidence and evidence.hdr_evidence))


_COLOR_CODES = {
    "primaries": {"bt709": 1, "bt470bg": 5, "smpte170m": 6, "smpte240m": 7, "bt2020": 9},
    "transfer": {"bt709": 1, "gamma22": 4, "gamma28": 5, "smpte170m": 6, "smpte240m": 7,
        "iec61966-2-1": 13, "bt2020-10": 14, "bt2020-12": 15, "smpte2084": 16, "arib-std-b67": 18},
    "matrix": {"gbr": 0, "bt709": 1, "bt470bg": 5, "smpte170m": 6, "smpte240m": 7, "bt2020nc": 9, "bt2020c": 10},
    "range": {"tv": 1, "pc": 2},
}


def matroska_color_signal(properties: Mapping) -> ColorSignal:
    names = ("color_primaries", "color_transfer_characteristics", "color_matrix_coefficients", "color_range")
    values = []
    for field, name in zip(_FIELDS, names, strict=True):
        raw = str(properties.get(name, ""))
        values.append(next((label for label, code in _COLOR_CODES[field].items() if str(code) == raw), canonical_color(raw)))
    return ColorSignal(*values)


def can_convert_sdr(signal: ColorSignal) -> bool:
    return signal.complete and signal.transfer not in PQ_OR_HLG and all(getattr(signal, name) in _COLOR_CODES[name] for name in _FIELDS)


def zscale_sdr(source: ColorSignal, target: ColorSignal) -> str:
    if not can_convert_sdr(source) or not can_convert_sdr(target):
        raise ValueError("Unvollständige oder ungeeignete SDR-Farbparameter.")
    parts = [f"{name}in={_COLOR_CODES[name][getattr(source, name)]}" for name in _FIELDS[:-1]]
    parts += [f"{name}={_COLOR_CODES[name][getattr(target, name)]}" for name in _FIELDS[:-1]]
    parts += [f"rangein={'full' if source.range == 'pc' else 'limited'}", f"range={'full' if target.range == 'pc' else 'limited'}"]
    return "zscale=" + ":".join(parts)


def set_color_params(signal: ColorSignal) -> str:
    names = ("color_primaries", "color_trc", "colorspace", "range")
    return "setparams=" + ":".join(f"{name}={_COLOR_CODES[key][getattr(signal, key)]}" for name, key in zip(names, _FIELDS, strict=True))


def color_output_args(signal: ColorSignal) -> list[str]:
    names = ("-color_primaries", "-color_trc", "-colorspace", "-color_range")
    return [item for arg, key in zip(names, _FIELDS, strict=True) for item in (arg, getattr(signal, key))]
