"""Compare DragonTools HEVC profiles against reproducible, lossless test clips."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from dragontools.core.codec_profile_assistant import profile_for_assistant_key
from dragontools.core.process_runner import subprocess_no_window_kwargs
from dragontools.core.tool_paths import get_tool_paths
from dragontools.worker.encoder_args import _vid_args
from dragontools.worker.hdr10_color import HDR10_OUTPUT_ARGS, hdr10_setparams_filter
from dragontools.worker.quality_metrics_service import QualityMetricsService

WIDTH, HEIGHT, RATE, DURATION = 1920, 1080, 24, 4
MEASURED_PROFILES = ("h265_measured_fast", "h265_measured_balanced", "h265_measured_small")
TIMING = f"s={WIDTH}x{HEIGHT}:r={RATE}:d={DURATION}"
MOTION = f"testsrc2={TIMING},boxblur=1:1"
CLIPS = {
    "Bewegung": f"{MOTION},noise=all_seed=13:alls=7:allf=t+u",
    "Animation": (
        f"color=c=0x203973:{TIMING},drawbox=x=0:y=350:w=iw:h=420:c=0x5274a8:t=fill[bg];"
        f"color=c=0xf28940:s=420x360:r={RATE}:d={DURATION},"
        "drawbox=x=50:y=50:w=320:h=260:c=0xfbf0d5:t=10[fg];"
        "[bg][fg]overlay=x='100+140*t':y='200+90*sin(t*4)'"
    ),
    "Korn": f"{MOTION},noise=all_seed=28:alls=32:allf=t+u",
    "HDR-PQ": (
        f"gradients={TIMING}:seed=58:c0=0x151225:c1=0xf5bd70:c2=0x465b73:n=3:speed=0.08,"
        "format=yuv420p10le"
    ),
}


def _candidate_profiles():
    candidates = {key: profile_for_assistant_key("h265", key) for key in MEASURED_PROFILES}
    for preset in ("fast", "medium"):
        for crf in (22, 25):
            profile = profile_for_assistant_key("h265", "h265_film_balanced_cpu")
            profile.update(crf=crf, preset=preset)
            candidates[f"x265-{preset}-{crf}"] = profile
    for preset, cq, multipass in (("p4", 23, "disabled"), ("p6", 23, "disabled"),
                                  ("p6", 23, "qres"), ("p6", 26, "qres")):
        profile = profile_for_assistant_key("h265", "h265_nvenc_fast")
        profile["crf"] = cq
        profile["encoder_options"].update(preset=preset, cq=cq, multipass=multipass)
        candidates[f"nvenc-{preset}-{cq}-{multipass}"] = profile
    return candidates


class _Runner:
    def run(self, cmd, *, label):
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                                timeout=180, **subprocess_no_window_kwargs())
        if result.returncode:
            raise RuntimeError(f"{label}: {result.stderr[-2300:]}")
        return result.returncode, result.stdout, result.stderr


def _run_ffmpeg(ffmpeg, runner, *args, label):
    runner.run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *args], label=label)


def _create_reference(ffmpeg, runner, clip, path, color):
    _run_ffmpeg(
        ffmpeg, runner, "-f", "lavfi", "-i", clip, "-an", "-c:v", "ffv1",
        "-pix_fmt", "yuv420p10le", *color, str(path), label="Verlustfreie Referenz",
    )


def _validate_video(ffprobe, runner, output, hdr):
    _, stdout, _ = runner.run([
        ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries", "stream=codec_name,pix_fmt,color_transfer,color_primaries,color_space,color_range,nb_read_frames",
        "-of", "json", str(output),
    ], label="Ausgabe prüfen")
    stream, = json.loads(stdout)["streams"]
    if not (stream["codec_name"] == "hevc" and stream["pix_fmt"] == "yuv420p10le"
            and int(stream["nb_read_frames"]) == RATE * DURATION):
        raise RuntimeError(f"Unerwartete Ausgabe: {stream}")
    if hdr and (
        stream.get("color_transfer"), stream.get("color_primaries"),
        stream.get("color_space"), stream.get("color_range"),
    ) != ("smpte2084", "bt2020", "bt2020nc", "tv"):
        raise RuntimeError(f"Unerwartete HDR-Signalisierung: {stream}")


def _measure_quality(ffmpeg, runner, reference, output, hdr):
    service = QualityMetricsService(ffmpeg=ffmpeg, process_runner=runner)
    if hdr:
        metrics = (("pq_ssim", "ssim", "ssim"),)
    else:
        metrics = (("vmaf", "libvmaf", "libvmaf=n_threads=8"), ("ssim", "ssim", "ssim"))
    results = {}
    for label, metric, metric_filter in metrics:
        graph = QualityMetricsService.encoded_filter(metric_filter, reference_filters=())
        if hdr:
            # Compare the original PQ sample values in ten bits using SSIM.
            graph = graph.replace("format=yuv420p", "format=yuv420p10le")
        notes: list[str] = []
        value = service._measure([
            ffmpeg, "-hide_banner", "-nostats", "-i", str(reference), "-i", str(output),
            "-filter_complex", graph, "-f", "null", "-",
        ], metric=metric, label=label, notes=notes, max_error=180)
        if value is None:
            raise RuntimeError(" ".join(notes) or f"{label} hat keinen Messwert geliefert.")
        results[label] = value
    return results


def _measure_profile(tools, runner, profile, reference, output, color, repeats, hdr):
    options = dict(profile["encoder_options"])
    filters = []
    if hdr:
        options["_force_hdr10_vui"] = True
        options["_hdr10_opt_eligible"] = True
        filters = ["-vf", hdr10_setparams_filter(options)]
    video_args = _vid_args("h265", profile["crf"], profile["preset"], options)
    times = []
    for _ in range(repeats):
        start = perf_counter()
        _run_ffmpeg(tools.ffmpeg, runner, "-y", "-i", str(reference), "-map", "0:v:0",
                    *filters, *video_args, *color, str(output), label="Probecodierung")
        times.append(perf_counter() - start)
    _validate_video(tools.ffprobe, runner, output, hdr)
    quality = _measure_quality(tools.ffmpeg, runner, reference, output, hdr)
    return dict(seconds=round(median(times), 4), bytes=output.stat().st_size, **quality)


def main():
    candidates = _candidate_profiles()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", nargs="+", choices=candidates, default=list(MEASURED_PROFILES))
    parser.add_argument("--clips", nargs="+", choices=CLIPS, default=list(CLIPS))
    parser.add_argument("--repeats", type=int, default=2, choices=range(1, 6))
    args = parser.parse_args()
    tools = get_tool_paths()
    runner = _Runner()
    _, version, _ = runner.run([tools.ffmpeg, "-version"], label="FFmpeg-Version")
    print(json.dumps({"ffmpeg": version.splitlines()[0], "width": WIDTH, "height": HEIGHT,
                      "fps": RATE, "seconds": DURATION, "repeats": args.repeats}), flush=True)
    with TemporaryDirectory(prefix="dragontools-profile-bench-") as directory:
        reference = Path(directory) / "reference.mkv"
        output = Path(directory) / "output.mkv"
        for clip_name in args.clips:
            hdr = clip_name == "HDR-PQ"
            color = HDR10_OUTPUT_ARGS if hdr else [
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            ]
            _create_reference(tools.ffmpeg, runner, CLIPS[clip_name], reference, color)
            for name in args.profiles:
                stats = _measure_profile(
                    tools, runner, candidates[name], reference, output, color, args.repeats, hdr,
                )
                print(json.dumps(dict(profile=name, clip=clip_name, **stats)), flush=True)
            reference.unlink()


if __name__ == "__main__":
    main()
