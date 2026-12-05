# Dragon HDR10+ Generator

Standalone CLI component for DragonTools and independent use.

Version `0.3.0` analyzes PQ/HDR10 video and writes an `hdr10plus_tool`-compatible
ST 2094-40 JSON file in **Profile A** or **Profile B**.

## Contract

```text
HDRPlusGenerator --version
HDRPlusGenerator analyze --input <video> --output <hdr10plus.json>
HDRPlusGenerator analyze --input <video> --output <hdr10plus.json> --profile B --target-nits 400
```

stdout contains exactly one JSON object. Progress and diagnostics are written to
stderr so DragonTools can safely consume stdout.

The pipeline is:

```text
final PQ / BT.2020 picture stream
  -> ffprobe validation
  -> ffmpeg full-frame temporal scan (spatially reduced analysis surface)
  -> PQ RGB linearization
  -> scene detection
  -> scene MaxSCL / AverageMaxRGB / HDR10+ luminance distributions
  -> optional per-scene tone-mapping curve for Profile B
  -> ST 2094-40 hdr10plus.json
```

The generator does not inject metadata, remux files or replace sources.
DragonTools keeps those transactional steps in its existing `hdr10plus_tool`
pipeline.

## Analysis model

Every video frame is decoded so scene/frame alignment stays exact. For speed the
analysis image is spatially reduced (default width 256 pixels, aspect ratio
preserved). The generator derives linearized maxRGB statistics from PQ RGB:

- MaxSCL per RGB channel
- AverageRGB / AverageMaxRGB
- 1%, 25%, 50%, 75%, 90%, 95%, 99.98% percentiles
- DistributionY99 from the per-frame 99.99% percentile
- DistributionY100nit from the percentage of pixels <= 100 nits
- histogram-based scene boundaries

The emitted classic JSON uses the canonical distribution indices
`[1,5,10,25,50,75,90,95,99]` and luminance values in 0.1 nit units as expected
by `hdr10plus_tool`.

Profile A is the default and carries the measured scene statistics. Profile B
adds a knee point and nine Bézier anchors per scene. It uses the measured peak
and 95th percentile to derive a smooth highlight-compression curve for a
reference display. The default reference brightness is 400 nits. The
calculation is automatic and devices can adapt the curve to their own displays.

## Optional tuning

```text
--ffmpeg <path>
--ffprobe <path>

Both options accept absolute executable paths (including spaces/Unicode). If omitted, the standalone generator falls back to `ffmpeg` / `ffprobe` from `PATH`. DragonTools passes its resolved bundled/configured paths explicitly.
--analysis-width 256
--profile A
--target-nits 400
--scene-threshold 0.32
--min-scene-frames 6
```

Increasing `--analysis-width` improves spatial measurement fidelity at the cost
of analysis time and memory bandwidth. Temporal sampling is never reduced.
The `--target-nits` value applies to Profile B.

## Requirements

- Python 3.12+
- NumPy 2.x
- FFmpeg + ffprobe

`build.bat` checks/installs NumPy and PyInstaller before building the standalone
EXE.
