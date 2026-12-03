"""Resolve output size estimates and codec-supported video bitrate controls."""
from __future__ import annotations

from dataclasses import dataclass

from .media_duration import positive_seconds
from .type_utils import _safe_int


MAX_OUTPUT_SIZE_MIB = 1_000_000
MAX_VIDEO_RATE_KBPS = 100_000
MAX_VIDEO_BUFFER_KBIT = 1_000_000
MAX_AV1_FILM_GRAIN = 50

# Allow for the mux, metadata and subtitle payload in normal conversions.
_VIDEO_AUDIO_BUDGET_FRACTION = 0.98


@dataclass(frozen=True, slots=True)
class VideoRateControl:
    size_mib: int = 0
    peak_kbps: int = 0
    buffer_kbit: int = 0

    @classmethod
    def from_options(cls, options: dict) -> VideoRateControl:
        return cls(
            bounded_video_option(options, "output_size_target_mib", MAX_OUTPUT_SIZE_MIB),
            bounded_video_option(options, "video_peak_kbps", MAX_VIDEO_RATE_KBPS),
            bounded_video_option(options, "video_buffer_kbit", MAX_VIDEO_BUFFER_KBIT),
        )

    def validate(self, encoder: str) -> None:
        if not (self.size_mib or self.peak_kbps):
            return
        if encoder not in {"cpu", "nvenc"}:
            raise ValueError("Dateigrößenziel und Spitzenbitrate sind für CPU und NVENC verfügbar.")

    def peak_arguments(self, codec: str, encoder: str, target_kbps: int = 0) -> tuple[int, int]:
        peak = self.peak_kbps
        if not peak:
            return 0, 0
        # SVT's client buffer is supported in CBR, where average and maximum match.
        svt = codec == "av1" and encoder == "cpu"
        if svt and target_kbps:
            peak = min(peak, target_kbps)
        buffer = self.buffer_kbit or 2 * peak
        if svt and not 20 <= buffer * 1000 / peak <= 10_000:
            raise ValueError("Für SVT-AV1 muss der Puffer zwischen 0,02 und 10 Sekunden der Videodatenrate entsprechen.")
        return peak, buffer

    def average_video_kbps(self, media, audio_plan, estimates=None) -> int:
        duration = _video_duration(media)
        audio_bits = sum(_audio_payload_bits(decision, duration, estimates or {}) for decision in audio_plan)
        available_bits = self.size_mib * 1024**2 * 8 * _VIDEO_AUDIO_BUDGET_FRACTION - audio_bits
        average_kbps = int(available_bits // (duration * 1000))
        if average_kbps <= 0:
            raise ValueError("Das Dateigrößenziel lässt nach Audio und Containerreserve keine Videobitrate übrig.")
        return min(average_kbps, self.peak_kbps or MAX_VIDEO_RATE_KBPS)


def bounded_video_option(options: dict, key: str, maximum: int) -> int:
    return max(0, min(maximum, _safe_int(options.get(key), 0)))


def rate_uses_average_for_peak(codec: str, encoder: str) -> bool:
    return encoder == "nvenc" or (codec == "av1" and encoder == "cpu")


def plan_video_rate(media, override, container: str, codec: str, options: dict, *,
                    pipeline: str = "standard", estimate_audio=None, audio_plan=None) -> dict:
    rate = VideoRateControl.from_options(options)
    encoder = str(options.get("encoder") or "cpu").strip().lower()
    grain = bounded_video_option(options, "av1_film_grain", MAX_AV1_FILM_GRAIN) if encoder == "cpu" and codec == "av1" else 0
    if pipeline in {"av1_dv", "av1_hdrplus"}:
        if rate.size_mib or rate.peak_kbps:
            raise ValueError("Dateigrößenziel und Spitzenbitrate sind in den AV1-Metadaten-Betapfaden nicht verfügbar.")
        return {"grain_note": "Filmkorn-Synthese steht im normalen SVT-AV1-Pfad zur Verfügung."} if grain else {}
    rate.validate(encoder)
    result = {}
    if rate.size_mib:
        if audio_plan is None:
            from ..rules.audio_plan import compute_audio_track_plan

            audio_plan = compute_audio_track_plan(media.audio_streams, override, container)
        missing = {decision.stream.index for decision in audio_plan
                   if not decision.needs_transcode and _safe_int(decision.target_bitrate, 0) <= 0}
        can_probe = missing and estimate_audio and getattr(media, "ffmpeg_stream_indices_trusted", True)
        estimates = estimate_audio(media.path, _video_duration(media), missing) if can_probe else {}
        average = rate.average_video_kbps(media, audio_plan, estimates)
        result.update(size_mib=rate.size_mib, average_kbps=average)
        if estimates:
            result["estimated_audio"] = sorted(estimates)
    if rate.peak_kbps:
        peak, buffer = rate.peak_arguments(codec, encoder, result.get("average_kbps", 0))
        result.update(peak_kbps=peak, buffer_kbit=buffer)
        if rate_uses_average_for_peak(codec, encoder) and not rate.size_mib:
            result["average_kbps"] = peak
            result["bitrate_mode"] = "NVENC-VBR" if encoder == "nvenc" else "SVT-AV1 CBR"
    if grain:
        result["film_grain"] = grain
    return result


def video_rate_description(plan: dict) -> list[str]:
    lines = []
    if plan.get("size_mib"):
        lines.append(f"Dateigrößenziel {plan['size_mib']} MiB · mittlere Videobitrate {plan['average_kbps']} kbit/s.")
    elif plan.get("average_kbps"):
        lines.append(f"{plan['bitrate_mode']} · mittlere Zielbitrate {plan['average_kbps']} kbit/s.")
    if plan.get("peak_kbps"):
        lines.append(f"Video-Spitzenbitrate {plan['peak_kbps']} kbit/s · Puffer {plan['buffer_kbit']} kbit.")
    if plan.get("film_grain"):
        lines.append(f"AV1-Filmkorn-Synthese · Stärke {plan['film_grain']}.")
    if plan.get("grain_note"):
        lines.append(plan["grain_note"])
    if tracks := plan.get("estimated_audio"):
        lines.append("Kopierte Audiobitrate aus Paketstichprobe geschätzt für "
                     + ", ".join(f"Spur #{index}" for index in tracks) + ".")
    return lines


def _video_duration(media) -> float:
    duration = positive_seconds(getattr(getattr(media, "primary_video", None), "duration_s", None))
    duration = duration or positive_seconds(getattr(media, "duration_s", None))
    if duration is None:
        raise ValueError("Für das Dateigrößenziel fehlt die Videolaufzeit.")
    return duration


def _audio_payload_bits(decision, video_duration: float, estimates) -> float:
    stream = decision.stream
    seconds = positive_seconds(getattr(stream, "duration_s", None)) or video_duration
    bitrate = _safe_int(decision.target_bitrate, 0)
    if decision.needs_transcode:
        bitrate = max(64 if decision.is_extra_stereo else 1, bitrate // 1000 if bitrate > 0 else 256) * 1000
    elif bitrate <= 0:
        bitrate = estimates.get(stream.index, 0)
        if not bitrate:
            raise ValueError(f"Für das Dateigrößenziel fehlt die Bitrate der kopierten Audiospur #{stream.index}.")
    return seconds * bitrate
