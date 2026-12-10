from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from dragontools.tests.ci_requirements import external_media_environment
from dragontools.worker.dv_mp4box_muxer import DVMP4BoxMuxer
from dragontools.worker.dv_rpu_service import DVRpuService
from dragontools.worker.hdr10plus_bitstream_service import HDR10PlusBitstreamService
from dragontools.worker.tool_runner import run_tool


pytestmark = pytest.mark.dv_hdr_integration

_DOVI_GENERATOR_CONFIG = {
    "cm_version": "V40",
    "length": 10,
    "level6": {
        "max_display_mastering_luminance": 1000,
        "min_display_mastering_luminance": 1,
        "max_content_light_level": 1000,
        "max_frame_average_light_level": 400,
    },
}

# Small valid Profile-B metadata sample derived from hdr10plus_tool's public
# single-frame test fixture. Keeping the fixture local makes CI deterministic
# and does not require downloading copyrighted media.
_HDR10PLUS_SINGLE_FRAME = {
    "JSONInfo": {"HDR10plusProfile": "B", "Version": "1.0"},
    "SceneInfo": [
        {
            "BezierCurveData": {
                "Anchors": [143, 298, 447, 592, 731, 864, 891, 917, 938],
                "KneePointX": 164,
                "KneePointY": 240,
            },
            "LuminanceParameters": {
                "AverageRGB": 263,
                "LuminanceDistributions": {
                    "DistributionIndex": [1, 5, 10, 25, 50, 75, 90, 95, 99],
                    "DistributionValues": [0, 6080, 92, 1, 4, 107, 726, 1784, 5843],
                },
                "MaxScl": [7768, 6589, 6912],
            },
            "NumberOfWindows": 1,
            "TargetedSystemDisplayMaximumLuminance": 400,
            "SceneFrameIndex": 0,
            "SceneId": 0,
            "SequenceFrameIndex": 0,
        }
    ],
    "SceneInfoSummary": {"SceneFirstFrameIndex": [0], "SceneFrameNumbers": [1]},
    "ToolInfo": {"Tool": "hdr10plus_tool", "Version": "1.7.2"},
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(command: list[str], *, timeout: int = 180):
    result = run_tool(
        command,
        label="DV/HDR integration",
        timeout_s=timeout,
        timeout_mode="absolute",
        worker=None,
        log=lambda *_: None,
    )
    assert result.returncode == 0, (
        f"Command failed ({result.returncode}): {' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert not result.timed_out
    assert not result.aborted
    return result


def _run_callback(command, allow_error=False, **_kwargs):
    result = run_tool(
        list(command),
        label="DV/HDR integration service",
        timeout_s=180,
        timeout_mode="absolute",
        worker=None,
        log=lambda *_: None,
    )
    if not allow_error:
        assert result.returncode == 0, result.combined_output
    return result.returncode


def _make_hevc(*, ffmpeg: str, target: Path, frames: int) -> None:
    _run([
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-f", "lavfi",
        "-i", f"color=c=black:s=128x72:r=24:d={max(1, frames) / 24:.6f}",
        "-frames:v", str(frames),
        "-c:v", "libx265",
        "-preset", "ultrafast",
        "-x265-params", "log-level=error:repeat-headers=1",
        "-pix_fmt", "yuv420p10le",
        "-an", "-sn", "-dn",
        "-f", "hevc",
        str(target),
    ], timeout=300)
    assert target.is_file() and target.stat().st_size > 1024


def _extract_hevc_from_mp4(*, ffmpeg: str, source: Path, target: Path) -> None:
    _run([
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", str(source),
        "-map", "0:v:0",
        "-c:v", "copy",
        "-bsf:v", "hevc_mp4toannexb",
        "-an", "-sn", "-dn",
        "-f", "hevc",
        str(target),
    ])
    assert target.is_file() and target.stat().st_size > 1024


def test_real_dolby_vision_rpu_and_mp4box_roundtrip(tmp_path: Path):
    env = external_media_environment()
    assert not env.missing
    assert env.ffmpeg and env.ffprobe and env.dovi_tool and env.mp4box

    base_hevc = tmp_path / "base.hevc"
    dovi_config = tmp_path / "dovi-generator.json"
    source_rpu = tmp_path / "source.rpu"
    injected_hevc = tmp_path / "injected.hevc"
    injected_rpu = tmp_path / "injected.rpu"
    final_mp4 = tmp_path / "final.mp4"
    final_hevc = tmp_path / "final.hevc"
    final_rpu = tmp_path / "final.rpu"
    logs: list[tuple[str, str]] = []

    _make_hevc(ffmpeg=env.ffmpeg, target=base_hevc, frames=10)
    dovi_config.write_text(json.dumps(_DOVI_GENERATOR_CONFIG), encoding="utf-8")
    _run([env.dovi_tool, "generate", "-j", str(dovi_config), "-o", str(source_rpu)])
    assert source_rpu.is_file() and source_rpu.stat().st_size > 0

    summary = _run([env.dovi_tool, "info", "-s", str(source_rpu)])
    summary_text = f"{summary.stdout}\n{summary.stderr}".casefold()
    assert "frames: 10" in summary_text
    assert "profile: 8" in summary_text

    rpu_service = DVRpuService(
        dovi_tool_path=env.dovi_tool,
        log=lambda message, level: logs.append((level, message)),
    )
    assert rpu_service.inject_rpu(
        _run_callback,
        input_hevc=base_hevc,
        input_rpu=source_rpu,
        output_hevc=injected_hevc,
    )
    assert rpu_service.extract_rpu(
        _run_callback,
        input_hevc=injected_hevc,
        output_rpu=injected_rpu,
    )
    assert _sha256(injected_rpu) == _sha256(source_rpu)

    muxer = DVMP4BoxMuxer(mp4box_path=env.mp4box, audio_track_name=lambda _meta: "")
    assert muxer.mux_final_output(
        _run_callback,
        output_path=str(final_mp4),
        injected_hevc=injected_hevc,
        mux_tracks=[],
    )
    assert final_mp4.is_file() and final_mp4.stat().st_size > 1024

    # Prove that the final MP4 still contains the exact RPU after a real
    # MP4Box container roundtrip.
    _extract_hevc_from_mp4(ffmpeg=env.ffmpeg, source=final_mp4, target=final_hevc)
    assert rpu_service.extract_rpu(
        _run_callback,
        input_hevc=final_hevc,
        output_rpu=final_rpu,
    )
    assert _sha256(final_rpu) == _sha256(source_rpu)

    probe = _run([
        env.ffprobe,
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name",
        "-of", "default=nw=1:nk=1",
        str(final_mp4),
    ])
    assert probe.stdout.strip().casefold() in {"hevc", "h265"}


def test_real_hdr10plus_extract_inject_verify_roundtrip(tmp_path: Path):
    env = external_media_environment()
    assert not env.missing
    assert env.ffmpeg and env.hdr10plus_tool

    base_hevc = tmp_path / "hdr-base.hevc"
    source_json = tmp_path / "hdr-source.json"
    injected_hevc = tmp_path / "hdr-injected.hevc"
    verify_json = tmp_path / "hdr-verify.json"
    logs: list[tuple[str, str]] = []

    _make_hevc(ffmpeg=env.ffmpeg, target=base_hevc, frames=1)
    source_json.write_text(
        json.dumps(_HDR10PLUS_SINGLE_FRAME, indent=2),
        encoding="utf-8",
    )

    service = HDR10PlusBitstreamService(
        hdr10plus_tool_path=env.hdr10plus_tool,
        log=lambda message, level: logs.append((level, message)),
    )
    assert service.inject_metadata(
        _run_callback,
        input_hevc=base_hevc,
        metadata_json=source_json,
        output_hevc=injected_hevc,
    )
    assert service.verify_metadata(
        _run_callback,
        source_stream=injected_hevc,
        scratch_json=verify_json,
        expected_json=source_json,
    )



def _make_pq_hevc(*, ffmpeg: str, target: Path, frames: int) -> None:
    _run([
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-f", "lavfi",
        "-i", f"testsrc2=s=128x72:r=24:d={max(1, frames) / 24:.6f}",
        "-frames:v", str(frames),
        "-c:v", "libx265",
        "-preset", "ultrafast",
        "-x265-params",
        "log-level=error:repeat-headers=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
        "-pix_fmt", "yuv420p10le",
        "-color_primaries", "bt2020",
        "-color_trc", "smpte2084",
        "-colorspace", "bt2020nc",
        "-an", "-sn", "-dn",
        "-f", "hevc",
        str(target),
    ], timeout=300)
    assert target.is_file() and target.stat().st_size > 1024


def test_real_generated_hdr10plus_metadata_inject_extract_roundtrip(tmp_path: Path):
    """Prove that metadata created by our generator is accepted by hdr10plus_tool."""
    import sys

    env = external_media_environment()
    assert not env.missing
    assert env.ffmpeg and env.ffprobe and env.hdr10plus_tool

    generator_src = Path(__file__).resolve().parents[2] / "dragon_hdr10plus_generator" / "src"
    sys.path.insert(0, str(generator_src))
    try:
        from dragon_hdr10plus_generator.analyzer.decoder import probe_video
        from dragon_hdr10plus_generator.analyzer.scanner import scan_pq_video
        from dragon_hdr10plus_generator.metadata.json_writer import write_json_atomic
        from dragon_hdr10plus_generator.metadata.st2094_40 import build_st2094_40_metadata

        base_hevc = tmp_path / "generated-base.hevc"
        generated_json = tmp_path / "generated-hdr10plus.json"
        injected_hevc = tmp_path / "generated-injected.hevc"
        extracted_json = tmp_path / "generated-extracted.json"

        _make_pq_hevc(ffmpeg=env.ffmpeg, target=base_hevc, frames=6)
        probe = probe_video(base_hevc, ffprobe=env.ffprobe, timeout_s=30)
        assert probe.transfer.casefold() in {"smpte2084", "pq"}
        assert probe.primaries.casefold().replace("_", "").replace("-", "") in {"bt2020", "rec2020"}

        scan = scan_pq_video(
            base_hevc,
            probe,
            ffmpeg=env.ffmpeg,
            analysis_width=64,
            inactivity_timeout_s=30,
            progress_interval_s=0.25,
        )
        assert len(scan.frames) == 6
        metadata = build_st2094_40_metadata(scan.frames, min_scene_frames=1, tool_version="integration-test")
        write_json_atomic(generated_json, metadata)

        service = HDR10PlusBitstreamService(
            hdr10plus_tool_path=env.hdr10plus_tool,
            log=lambda *_: None,
        )
        assert service.inject_metadata(
            _run_callback,
            input_hevc=base_hevc,
            metadata_json=generated_json,
            output_hevc=injected_hevc,
        )
        assert service.verify_metadata(
            _run_callback,
            source_stream=injected_hevc,
            scratch_json=extracted_json,
            expected_json=generated_json,
        )
    finally:
        try:
            sys.path.remove(str(generator_src))
        except ValueError:
            pass


@pytest.mark.parametrize("profile", ["A", "B"])
def test_real_built_hdr10plus_generator_exe_uses_explicit_tool_paths(tmp_path: Path, profile):
    """Exercise the packaged generator process, not only its Python library."""
    exe = Path(os.environ.get("DRAGONTOOLS_HDR10PLUS_GENERATOR_EXE", ""))
    if not exe.is_file():
        pytest.skip("Built HDRPlusGenerator.exe not provided by the integration runner")

    env = external_media_environment()
    assert not env.missing
    assert env.ffmpeg and env.ffprobe and env.hdr10plus_tool

    base_hevc = tmp_path / "generator-exe-base.hevc"
    generated_json = tmp_path / "generator-exe.json"
    injected_hevc = tmp_path / "generator-exe-injected.hevc"
    extracted_json = tmp_path / "generator-exe-extracted.json"
    _make_pq_hevc(ffmpeg=env.ffmpeg, target=base_hevc, frames=6)

    from dragontools.worker.hdr10plus_generator_client import HDR10PlusGeneratorClient

    client = HDR10PlusGeneratorClient(
        str(exe),
        ffmpeg_path=env.ffmpeg,
        ffprobe_path=env.ffprobe,
    )
    result = client.analyze(base_hevc, generated_json, timeout_s=60, profile=profile, target_nits=600)
    assert result.success, (result.error, result.message, result.command)
    assert generated_json.is_file() and generated_json.stat().st_size > 0
    assert "--ffmpeg" in result.command and env.ffmpeg in result.command
    assert "--ffprobe" in result.command and env.ffprobe in result.command
    payload = json.loads(generated_json.read_text(encoding="utf-8"))
    assert payload["JSONInfo"]["HDR10plusProfile"] == profile
    assert all(("BezierCurveData" in frame) is (profile == "B") for frame in payload["SceneInfo"])

    service = HDR10PlusBitstreamService(hdr10plus_tool_path=env.hdr10plus_tool, log=lambda *_: None)
    assert service.inject_metadata(
        _run_callback,
        input_hevc=base_hevc,
        metadata_json=generated_json,
        output_hevc=injected_hevc,
    )
    assert service.verify_metadata(
        _run_callback,
        source_stream=injected_hevc,
        scratch_json=extracted_json,
        expected_json=generated_json,
    )


@pytest.mark.parametrize(("container", "hdrplus_mode", "video_flags"), [
    ("mkv", "generate", "default+original+comment+hearing_impaired+visual_impaired+descriptions"),
    ("mp4", "generate", "default+original"),
    ("mkv", "existing", "default"), ("mkv", "off", "default+original"),
    ("mkv", "generate", "default+dub"), ("mkv", "generate", "default"),
])
def test_real_dv81_generation_preserves_timing_and_tracks(tmp_path, container, hdrplus_mode, video_flags):
    from dragontools.worker.dv81_generation_service import HDRMetadataRemuxService
    from dragontools.worker.hdr10plus_generator_client import HDR10PlusGeneratorClient

    exe = Path(os.environ.get("DRAGONTOOLS_HDR10PLUS_GENERATOR_EXE", ""))
    if not exe.is_file():
        pytest.skip("Built HDRPlusGenerator.exe not provided by the integration runner")
    env = external_media_environment()
    assert not env.missing
    tools = SimpleNamespace(
        ffprobe=env.ffprobe, ffmpeg=env.ffmpeg, mkvmerge=env.mkvmerge, dovi_tool=env.dovi_tool,
        hdr10plus_tool=env.hdr10plus_tool, hdr10plus_generator=str(exe),
    )
    source = tmp_path / f"base.{container}"
    subs = tmp_path / "sub.srt"
    subs.write_text("1\n00:00:00,250 --> 00:00:00,750\nTest\n", encoding="ascii")
    chapters = tmp_path / "chapters.txt"
    chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2000\ntitle=Testkapitel\n", encoding="ascii")
    _run([
        env.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x96:r=24:d=2",
        "-f", "lavfi", "-i", "sine=d=2", "-i", str(subs), "-i", str(chapters),
        "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map_chapters", "3",
        "-vf", "setpts=PTS+gte(N\\,15),setsar=4320/4319:max=10000", "-fps_mode", "vfr",
        "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
        "-x265-params", "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
        "-c:a", "aac", "-metadata:s:a:0", "language=jpn", "-c:s", "mov_text" if container == "mp4" else "srt",
        "-metadata:s:s:0", "language=deu", "-disposition:s:0", "forced",
        "-disposition:v:0", video_flags,
        str(source),
    ])
    if hdrplus_mode == "existing":
        metadata = tmp_path / "source.json"
        raw = tmp_path / "base.hevc"
        _run([env.ffmpeg, "-v", "error", "-i", str(source), "-map", "0:v", "-c", "copy", str(raw)])
        client = HDR10PlusGeneratorClient(str(exe), ffmpeg_path=env.ffmpeg, ffprobe_path=env.ffprobe)
        assert client.analyze(raw, metadata).success
        injected = tmp_path / "hdrplus.hevc"
        assert HDR10PlusBitstreamService(hdr10plus_tool_path=env.hdr10plus_tool, log=lambda *_: None).inject_metadata(
            _run_callback, input_hevc=raw, metadata_json=metadata, output_hevc=injected,
        )
        base = tmp_path / "existing.mkv"
        result = run_tool([env.mkvmerge, "-o", base, injected, "--no-video", source], timeout_s=30)
        assert result.returncode in (0, 1), result.combined_output
        source = base
        tools.hdr10plus_generator = str(tmp_path / "unavailable.exe")

    ctx = SimpleNamespace(
        output_path=source, strip_only=False, pipeline_verified_hdr10plus=False,
        effective_encoder_options={
            "hdr10plus_analysis_width": 512, "hdr10plus_profile": "B", "hdr10plus_target_nits": 600,
        },
        dv81_add_hdr10plus=hdrplus_mode == "generate", expected_media_contract=None,
    )
    checksum_command = [
        env.ffmpeg, "-v", "error", "-i", str(source), "-map", "0:v:0",
        "-fps_mode", "passthrough", "-f", "framemd5", "-",
    ]
    before = _run(checksum_command).stdout
    logger = SimpleNamespace(info=lambda *_: None, warn=lambda *_: None, error=lambda *_: None)
    HDRMetadataRemuxService(tools=tools, logger=logger).apply(ctx)
    assert ctx.pipeline_verified_dolby_vision
    assert ctx.pipeline_verified_hdr10plus == (hdrplus_mode != "off")
    after = _run(checksum_command).stdout
    assert [row.rsplit(",", 1)[-1] for row in before.splitlines() if row.startswith("0,")] == [
        row.rsplit(",", 1)[-1] for row in after.splitlines() if row.startswith("0,")
    ]


@pytest.mark.parametrize("first,second", [("--hdr10plus", "--dv81"), ("--dv81", "--hdr10plus")])
def test_real_metadata_cli_adds_selected_metadata_and_preserves_existing(tmp_path, monkeypatch, first, second):
    from dragontools import hdr_metadata_cli

    exe = Path(os.environ.get("DRAGONTOOLS_HDR10PLUS_GENERATOR_EXE", ""))
    if not exe.is_file():
        pytest.skip("Built HDRPlusGenerator.exe not provided by the integration runner")
    env = external_media_environment()
    assert not env.missing
    tools = SimpleNamespace(
        ffprobe=env.ffprobe, ffmpeg=env.ffmpeg, mkvmerge=env.mkvmerge, dovi_tool=env.dovi_tool,
        hdr10plus_tool=env.hdr10plus_tool, hdr10plus_generator=str(exe),
    )
    monkeypatch.setattr(hdr_metadata_cli, "get_tool_paths", lambda: tools)
    raw = tmp_path / "source.hevc"
    source = tmp_path / "source.mkv"
    target = tmp_path / "target.mkv"
    _make_pq_hevc(ffmpeg=env.ffmpeg, target=raw, frames=12)
    _run([env.mkvmerge, "-o", str(source), str(raw)])
    original = source.read_bytes()

    assert hdr_metadata_cli.main([str(source), first, "--profile", "A", "--output", str(target)]) == 0
    assert source.read_bytes() == original

    def metadata(path):
        report = _run([
            env.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_frames", "-of", "json", str(path),
        ])
        payload = json.loads(report.stdout)
        video = payload["streams"][0]
        dv81 = any(row.get("dv_profile") == 8 and row.get("dv_bl_signal_compatibility_id") == 1
                   for row in video.get("side_data_list", []))
        hdrplus = any("2094-40" in row["side_data_type"]
                      for frame in payload["frames"] for row in frame.get("side_data_list", []))
        return hdrplus, dv81

    assert metadata(target) == (first == "--hdr10plus", first == "--dv81")
    assert hdr_metadata_cli.main([str(target), second, "--profile", "A", "--replace-original"]) == 0
    assert metadata(target) == (True, True)
    assert source.read_bytes() == original
    embedded = tmp_path / "embedded.json"
    _run([env.hdr10plus_tool, "extract", str(target), "-o", str(embedded)])
    assert json.loads(embedded.read_text(encoding="utf-8"))["JSONInfo"]["HDR10plusProfile"] == "A"


def test_real_metadata_remux_rejects_sdr_without_publishing(tmp_path):
    from dragontools.worker.dv81_generation_service import HDRMetadataRemuxService

    env = external_media_environment()
    assert not env.missing
    raw = tmp_path / "sdr.hevc"
    source = tmp_path / "sdr.mkv"
    target = tmp_path / "untouched.mkv"
    _make_hevc(ffmpeg=env.ffmpeg, target=raw, frames=12)
    _run([env.mkvmerge, "-o", str(source), str(raw)])
    original = source.read_bytes()
    service = HDRMetadataRemuxService(tools=env, logger=lambda *_: None)
    with pytest.raises(ValueError, match="PQ"):
        service.remux(source, target, hdr10plus=True, dv81=True)
    assert source.read_bytes() == original
    assert not target.exists()


def test_real_metadata_remux_reuses_the_scan_after_a_failed_verification(tmp_path, monkeypatch):
    from dragontools.core import disk_space
    from dragontools.worker import hdr_scan_recovery
    from dragontools.worker.dv81_generation_service import HDRMetadataRemuxService
    from dragontools.worker.hdr10plus_generator_client import HDR10PlusGeneratorClient

    exe = Path(os.environ.get("DRAGONTOOLS_HDR10PLUS_GENERATOR_EXE", ""))
    if not exe.is_file():
        pytest.skip("Built HDRPlusGenerator.exe not provided by the integration runner")
    env = external_media_environment()
    tools = SimpleNamespace(
        ffprobe=env.ffprobe, ffmpeg=env.ffmpeg, mkvmerge=env.mkvmerge, dovi_tool=env.dovi_tool,
        hdr10plus_tool=env.hdr10plus_tool, hdr10plus_generator=str(exe),
    )
    raw, source, target = (tmp_path / name for name in ("pq.hevc", "base.mkv", "result.mkv"))
    _make_pq_hevc(ffmpeg=env.ffmpeg, target=raw, frames=12)
    _run([env.mkvmerge, "-o", str(source), str(raw)])
    before = _sha256(source)
    monkeypatch.setattr(hdr_scan_recovery, "app_documents_dir", lambda: tmp_path)
    service = HDRMetadataRemuxService(tools=tools, logger=lambda *_: None)
    with monkeypatch.context() as patch:
        patch.setattr(disk_space.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))
        with pytest.raises(OSError, match="Zu wenig freier Speicher"):
            service.remux(source, target, hdr10plus=True, dv81=True)
    assert not list(tmp_path.glob(".dragontools-hdr-*"))

    def failed_verification(*_args):
        raise ValueError("simulated mux verification failure")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_verify", failed_verification)
        with pytest.raises(ValueError, match="simulated mux verification failure"):
            service.remux(source, target, hdr10plus=True, dv81=True)
    assert _sha256(source) == before
    assert not target.exists()
    pending = tmp_path / "HDR-Wiederaufnahme"
    assert len(list(pending.rglob("*.json"))) == 1

    def rescan_with_new_settings(*_args, **_kwargs):
        raise RuntimeError("changed settings require a fresh scan")

    with monkeypatch.context() as patch:
        patch.setattr(HDR10PlusGeneratorClient, "analyze", rescan_with_new_settings)
        with pytest.raises(RuntimeError, match="changed settings require a fresh scan"):
            service.remux(source, target, hdr10plus=True, dv81=True,
                          encoder_options={"hdr10plus_analysis_width": 512})

    def unexpected_scan(*_args, **_kwargs):
        pytest.fail("the validated scan should have been reused")

    monkeypatch.setattr(HDR10PlusGeneratorClient, "analyze", unexpected_scan)
    result = service.remux(source, target, hdr10plus=True, dv81=True)
    assert result.has_hdr10plus and result.has_dv81 and result.output == target
    assert _sha256(source) == before
    assert not list(pending.rglob("*.json"))


def test_real_autocrop_preview_uses_detected_picture_area(tmp_path, qapp):
    from dragontools.gui.autocrop_preview_dialog import AutoCropPreviewDialog

    env = external_media_environment()
    source = tmp_path / "letterbox.mkv"
    _run([env.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=160x64:r=12:d=4",
          "-vf", "pad=160:96:0:16", "-c:v", "libx264", str(source)])
    preview = AutoCropPreviewDialog(
        str(source), tools=SimpleNamespace(ffmpeg=env.ffmpeg, ffprobe=env.ffprobe, mediainfo=""), parent=None,
        options={"autocrop_probe_start_s": 0, "autocrop_probe_duration_s": 2}, override={},
    )
    preview.worker.run()
    assert "crop=160:64:0:16" in preview.status.text()
    assert "Messpunkt bei 0.0 s" in preview.measurements.toPlainText()
    assert not preview.image.pixmap().isNull()


def test_real_hdrplus_edit_preserves_picture_and_dolby_vision(tmp_path):
    from dragontools.core.hdr10plus_profile_edit import HDR10PLUS_REMOVE, HDR10PLUS_TO_B
    from dragontools.worker.dv81_generation_service import HDRMetadataRemuxService

    exe = Path(os.environ.get("DRAGONTOOLS_HDR10PLUS_GENERATOR_EXE", ""))
    if not exe.is_file():
        pytest.skip("Built HDRPlusGenerator.exe not provided by the integration runner")
    env = external_media_environment()
    tools = SimpleNamespace(ffprobe=env.ffprobe, ffmpeg=env.ffmpeg, mkvmerge=env.mkvmerge, dovi_tool=env.dovi_tool,
                            hdr10plus_tool=env.hdr10plus_tool, hdr10plus_generator=str(exe))
    raw, plain, source, edited, removed = (tmp_path / name for name in (
        "raw.hevc", "plain.mkv", "hybrid.mkv", "profile-b.mkv", "without-hdrplus.mkv",
    ))
    _make_pq_hevc(ffmpeg=env.ffmpeg, target=raw, frames=12)
    _run([env.mkvmerge, "-o", str(plain), str(raw)])
    service = HDRMetadataRemuxService(tools=tools, logger=lambda *_: None)
    service.remux(plain, source, hdr10plus=True, dv81=True)
    before = _sha256(source)
    result = service.edit_hdr10plus(source, edited, action=HDR10PLUS_TO_B,
                                   encoder_options={"hdr10plus_target_nits": 650})
    assert result.has_hdr10plus and result.has_dv81
    result = service.edit_hdr10plus(edited, removed, action=HDR10PLUS_REMOVE)
    assert not result.has_hdr10plus and result.has_dv81
    assert _sha256(source) == before
    metadata = tmp_path / "profile-b.json"
    _run([env.hdr10plus_tool, "extract", str(edited), "-o", str(metadata)])
    document = json.loads(metadata.read_text(encoding="utf-8"))
    assert document["JSONInfo"]["HDR10plusProfile"] == "B"
    assert {row["TargetedSystemDisplayMaximumLuminance"] for row in document["SceneInfo"]} == {650}
    assert _run([env.ffmpeg, "-v", "error", "-i", str(source), "-f", "framemd5", "-"]).stdout == _run(
        [env.ffmpeg, "-v", "error", "-i", str(removed), "-f", "framemd5", "-"],
    ).stdout
