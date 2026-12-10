from __future__ import annotations

from datetime import datetime
from pathlib import Path

from dragontools.core.batch_preflight import (
    build_batch_preflight_rows,
    format_batch_preflight_report,
    split_problem_rows,
)


def _base_preview(**updates):
    preview = {
        "video": {
            "available": True,
            "codec": "hevc",
            "width": 3840,
            "height": 2160,
            "bit_depth": 10,
            "is_hdr": False,
            "has_dv": False,
            "dv_profile": None,
            "has_hdr10plus": False,
        },
        "source_codec": "hevc",
        "analysis_source": "fake",
        "analysis_warnings": [],
        "pipeline": "standard",
        "target_container": "mkv",
        "dv_preserved": False,
        "hdr10plus_preserved": False,
        "ignored_hdr": [],
        "archive_reason": None,
        "audio": {
            "source_count": 1,
            "selection_count": 1,
            "selected_streams": [
                {
                    "index": 1,
                    "language": "de",
                    "source_codec": "dts",
                    "source_channels": 6,
                    "decision": "transcode",
                    "target_codec": "eac3",
                    "target_channels": 6,
                    "target_bitrate": 640,
                    "is_extra_stereo": False,
                }
            ],
        },
        "subtitles": {
            "source_count": 1,
            "burn_in": False,
            "container_copy_supported": True,
            "copy_candidate_count": 1,
            "burn_blocked_reason": None,
        },
        "move": {
            "planned_target": None,
            "available": False,
            "status": "not_present",
        },
        "overrides": {},
    }
    preview.update(updates)
    return preview


def test_preflight_size_target_can_reduce_or_raise_the_required_storage(tmp_path, monkeypatch):
    from dragontools.core import batch_preflight_storage as storage

    mib = 1024**2
    source = tmp_path / "source.mkv"
    source.write_bytes(b"fixture")
    target = tmp_path / "library"
    target.mkdir()
    monkeypatch.setattr(storage, "_disk_free", lambda directory: (700 if directory == target else 850) * mib)

    def preview(size_mib):
        return _base_preview(video_rate_plan={"size_mib": size_mib}, move={"planned_target": str(target)})

    small, warnings, error = storage.filesystem_preflight(
        str(source), preview(500), codec="h265", overwrite_original=True,
    )
    assert not error and not warnings
    assert small["output_required_bytes"] == small["move_required_bytes"] == 525 * mib
    assert small["estimated_output_bytes"] == 500 * mib

    large, warnings, error = storage.filesystem_preflight(
        str(source), preview(900), codec="h265", overwrite_original=False,
    )
    assert not error
    assert large["output_required_bytes"] == 945 * mib
    assert any("Ausgabeziel" in warning for warning in warnings)
    assert any("Verschiebe-Ziel" in warning for warning in warnings)

    hdr = storage._planned_storage(dict(preview(500), pipeline="hdrplus"), 400 * mib)
    assert hdr["output_required_bytes"] == 1925 * mib
    assert hdr["move_required_bytes"] == 525 * mib

    dv_generated = storage._planned_storage(dict(preview(500), generate_dv81=True), 400 * mib)
    assert dv_generated["output_required_bytes"] == 1541 * mib
    assert dv_generated["move_required_bytes"] == 525 * mib


def test_batch_storage_checks_separate_move_volumes_using_estimates(monkeypatch):
    from dragontools.core import batch_preflight_rows

    mib = 1024**2
    monkeypatch.setattr(batch_preflight_rows, "_storage_group_key", lambda path: path)
    rows = []
    for drive in ("first", "first", "second"):
        rows.append({
            "severity": "ok",
            "filesystem": {"source_size": 1500 * mib, "move_target_dir": drive,
                           "move_free_bytes": 1000 * mib, "move_required_bytes": 600 * mib,
                           "estimated_output_bytes": 570 * mib},
        })
    batch_preflight_rows._annotate_batch_storage(rows)
    assert [row["severity"] for row in rows] == ["warn", "warn", "ok"]
    assert "geschätzten Bedarfs mit Reserve" in rows[0]["warnings"][0]


def test_styled_mkv_subtitles_reserve_space_for_second_container_only_on_output_volume():
    from dragontools.core.batch_preflight_storage import _planned_storage

    mib = 1024**2
    preview = _base_preview(
        video_rate_plan={"size_mib": 1000}, subtitles={"styled_ass_internal": [{"index": 2}]},
    )
    storage = _planned_storage(preview, 800 * mib)
    assert storage["output_required_bytes"] == 2050 * mib
    assert storage["move_required_bytes"] == 1050 * mib

    storage = _planned_storage(dict(preview, video_rate_plan={}), 800 * mib)
    assert storage["output_required_bytes"] == 1600 * mib
    assert storage["move_required_bytes"] == 800 * mib


def test_batch_preflight_marks_clean_file_as_ok():
    def fake_preview(path, **kwargs):
        return _base_preview(
            video={**_base_preview()["video"], "has_dv": True, "dv_profile": "7"},
            pipeline="dv",
            target_container="mp4",
            dv_preserved=True,
            move={"planned_target": r"D:\Filme", "available": True, "status": "planned"},
        )

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)

    assert rows[0]["severity"] == "ok"
    assert rows[0]["problem"] is False
    assert "DV P7 erhalten" in rows[0]["hdr"]
    assert ".mp4" in rows[0]["target"]
    assert r"D:\Filme" in rows[0]["target"]


def test_batch_preflight_warns_for_ignored_dv_and_old_container():
    def fake_preview(path, **kwargs):
        return _base_preview(
            video={**_base_preview()["video"], "codec": "h264", "has_dv": True},
            source_codec="h264",
            ignored_hdr=["dv"],
            archive_reason="Quelldatei wird archiviert.",
        )

    rows = build_batch_preflight_rows([r"C:\in\film.avi"], preview_builder=fake_preview)
    ok_rows, problem_rows = split_problem_rows(rows)

    assert ok_rows == []
    assert len(problem_rows) == 1
    assert rows[0]["severity"] == "warn"
    assert any("Dolby Vision" in warning for warning in rows[0]["warnings"])
    assert any(".avi" in warning for warning in rows[0]["warnings"])


def test_batch_preflight_turns_analysis_exception_into_error_row():
    def fake_preview(path, **kwargs):
        raise RuntimeError("ffprobe fehlt")

    rows = build_batch_preflight_rows([r"C:\in\kaputt.mkv"], preview_builder=fake_preview)

    assert rows[0]["severity"] == "error"
    assert rows[0]["problem"] is True
    assert "ffprobe fehlt" in rows[0]["warnings"][0]


def test_batch_preflight_errors_when_no_video_stream_is_detected():
    def fake_preview(path, **kwargs):
        return _base_preview(video={"available": False})

    rows = build_batch_preflight_rows([r"C:\in\audio_only.mkv"], preview_builder=fake_preview)

    assert rows[0]["severity"] == "error"
    assert any("Kein Videostream" in warning for warning in rows[0]["warnings"])


def test_batch_preflight_filesystem_checks_show_planned_output(tmp_path):
    src = tmp_path / "film.mkv"
    src.write_bytes(b"input")

    def fake_preview(path, **kwargs):
        return _base_preview()

    rows = build_batch_preflight_rows(
        [str(src)],
        codec="h265",
        preview_builder=fake_preview,
        filesystem_checks=True,
    )

    assert rows[0]["severity"] == "ok"
    assert "film_H265.mkv" in rows[0]["target"]
    assert rows[0]["filesystem"]["final_output_path"].endswith("film_H265.mkv")


def test_batch_preflight_detects_overwrite_container_conflict(tmp_path):
    src = tmp_path / "film.mkv"
    src.write_bytes(b"input")
    conflict = tmp_path / "film.mp4"
    conflict.write_bytes(b"already there")

    def fake_preview(path, **kwargs):
        return _base_preview(target_container="mp4")

    rows = build_batch_preflight_rows(
        [str(src)],
        codec="h265",
        preview_builder=fake_preview,
        overwrite_original=True,
        filesystem_checks=True,
    )

    assert rows[0]["severity"] == "error"
    assert any("Zieldatei existiert bereits" in warning for warning in rows[0]["warnings"])


def test_batch_preflight_detects_move_conflict_with_other_video_extension(tmp_path):
    src = tmp_path / "film.mkv"
    move_dir = tmp_path / "ziel"
    src.write_bytes(b"input")
    move_dir.mkdir()
    (move_dir / "film.mp4").write_bytes(b"already there")

    def fake_preview(path, **kwargs):
        return _base_preview(
            move={
                "planned_target": str(move_dir),
                "available": True,
                "status": "planned",
            }
        )

    rows = build_batch_preflight_rows(
        [str(src)],
        codec="h265",
        preview_builder=fake_preview,
        overwrite_original=True,
        filesystem_checks=True,
    )

    assert any("Verschiebe-Zielkonflikt vorhanden" in warning for warning in rows[0]["warnings"])
    assert any("film.mp4" in warning for warning in rows[0]["warnings"])


def test_batch_preflight_pipeline_summary_shows_encoder_profile():
    def fake_preview(path, **kwargs):
        return _base_preview(
            overrides={
                "encoder_profile": {
                    "key": "film_nvenc",
                    "label": "Film NVENC",
                }
            }
        )

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)

    assert "Profil: Film NVENC" in rows[0]["pipeline"]


def test_batch_preflight_pipeline_summary_shows_strip_only_override():
    def fake_preview(path, **kwargs):
        return _base_preview(overrides={"processing_mode": "strip_only"})

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)

    assert "Strip-Only" in rows[0]["pipeline"]
    assert any("Strip-Only" in reason for reason in rows[0]["decision_reasons"])


def test_batch_preflight_warns_for_strip_only_dv_mp4_and_burn_in():
    def fake_preview(path, **kwargs):
        return _base_preview(
            video={
                **_base_preview()["video"],
                "has_dv": True,
                "has_hdr10plus": True,
            },
            target_container="mp4",
            subtitles={
                "source_count": 2,
                "burn_in": True,
                "container_copy_supported": True,
                "copy_candidate_count": 1,
                "burn_blocked_reason": None,
            },
            overrides={"processing_mode": "strip_only"},
        )

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)
    warnings = "\n".join(rows[0]["warnings"])

    assert rows[0]["severity"] == "warn"
    assert "Dolby Vision" in warnings
    assert "HDR10+" in warnings
    assert "Strip-Only + MP4" in warnings
    assert "Burn-In ist nicht möglich" in warnings


def test_batch_preflight_explains_rule_decisions():
    def fake_preview(path, **kwargs):
        return _base_preview(
            subtitles={
                "source_count": 2,
                "override_mode": "auto",
                "burn_in": True,
                "burn_candidate": {
                    "index": 3,
                    "language": "de",
                    "codec": "subrip",
                    "forced": True,
                },
                "container_copy_supported": True,
                "stream_copy_candidates": [
                    {
                        "index": 4,
                        "language": "de",
                        "codec": "ass",
                        "forced": False,
                    }
                ],
                "copy_candidate_count": 1,
                "burn_blocked_reason": None,
            }
        )

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)
    reasons = "\n".join(rows[0]["decision_reasons"])

    assert "Pipeline: Standardpfad" in reasons
    assert "Audio #1" in reasons
    assert "Burn-in gewinnt" in reasons
    assert "Stream-Copy" in reasons


def test_batch_preflight_shows_subtitle_sidecar_results():
    def fake_preview(path, **kwargs):
        return _base_preview(
            subtitles={
                "source_count": 1,
                "override_mode": "auto",
                "burn_in": False,
                "container_copy_supported": True,
                "stream_copy_candidates": [
                    {
                        "index": 2,
                        "language": "de",
                        "codec": "ass",
                        "forced": False,
                    }
                ],
                "copy_candidate_count": 1,
                "additional_sidecars_enabled": True,
                "text_to_srt_sidecar_enabled": True,
                "native_sidecar_candidates": [
                    {
                        "index": 2,
                        "language": "de",
                        "codec": "ass",
                        "forced": False,
                    }
                ],
                "native_sidecar_candidate_count": 1,
                "text_to_srt_candidates": [
                    {
                        "index": 2,
                        "language": "de",
                        "codec": "ass",
                        "forced": False,
                    }
                ],
                "text_to_srt_candidate_count": 1,
                "burn_blocked_reason": None,
            }
        )

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)
    reasons = "\n".join(rows[0]["decision_reasons"])

    assert rows[0]["subtitles"] == "Copy 1 | Sidecar 1 | Text->SRT 1"
    assert "Zusätzliche Sidecar-Regel: #2 de/ass wird extern gespeichert." in reasons
    assert "Text-zu-SRT-Regel: #2 de/ass wird zusätzlich als SRT-Sidecar gespeichert." in reasons


def test_rules_preview_derives_sidecar_candidates_from_selected_subtitles():
    from dragontools.core.models import AudioStream, MediaInfo, SubtitleStream, VideoStream
    from dragontools.core.rules_preview import build_rules_preview

    media_info = MediaInfo(
        path=r"C:\in\film.mkv",
        audio_streams=[AudioStream(index=1, language="de", forced=False, title=None, codec="aac", channels=2)],
        subtitle_streams=[SubtitleStream(index=2, language="de", forced=False, title=None, codec="ass")],
        video_streams=[VideoStream(index=0, codec="h264", width=1920, height=1080)],
        duration_s=120.0,
    )

    preview = build_rules_preview(
        r"C:\in\film.mkv",
        media_info=media_info,
        subtitle_rules={
            "language_priority": ["de"],
            "preferred_formats": ["ass", "srt"],
            "max_languages": 1,
            "tracks_per_language": 1,
            "additional_sidecars_enabled": True,
            "text_to_srt_sidecar_enabled": True,
        },
    )
    subtitles = preview["subtitles"]

    assert subtitles["copy_candidate_count"] == 1
    assert subtitles["native_sidecar_candidate_count"] == 1
    assert subtitles["text_to_srt_candidate_count"] == 1
    assert subtitles["native_sidecar_candidates"][0]["index"] == 2
    assert subtitles["text_to_srt_candidates"][0]["index"] == 2


def test_batch_preflight_report_includes_decisions_and_warnings():
    rows = [{
        "status": "Warnung",
        "severity": "warn",
        "name": "film.mkv",
        "path": r"C:\in\film.mkv",
        "video": "HEVC | 3840x2160",
        "hdr": "HDR10",
        "audio": "1/2 Spur(en)",
        "subtitles": "1 Untertitel",
        "target": r"D:\Ziel\film.mkv",
        "pipeline": "STANDARD -> .mkv",
        "profile": "Standard",
        "analysis_source": "fake",
        "decision_reasons": ["Audio #1 gewinnt wegen Sprache de."],
        "warnings": ["Verschiebe-Zielkonflikt vorhanden."],
    }]

    text = format_batch_preflight_report(
        rows,
        created_at=datetime(2026, 8, 22, 10, 30, 0),
    )

    assert "Regel-/Profil-Simulator aktuelle Queue - Dragon Tools" in text
    assert "Dateien: 1 | OK: 0 | Warnungen: 1 | Fehler: 0" in text
    assert "Profil: Standard" in text
    assert "Audio #1 gewinnt wegen Sprache de." in text
    assert "Verschiebe-Zielkonflikt vorhanden." in text


def test_batch_preflight_pipeline_summary_shows_manual_encoder_override():
    def fake_preview(path, **kwargs):
        return _base_preview(
            overrides={
                "encoder_override": {
                    "codec": "h265",
                    "encoder": "nvenc",
                    "quality": 20,
                    "preset": "p6",
                    "scale_mode": "1080p",
                }
            }
        )

    rows = build_batch_preflight_rows([r"C:\in\film.mkv"], preview_builder=fake_preview)

    assert "Encoder: NVENC CQ 20 | 1080p" in rows[0]["pipeline"]
    assert rows[0]["profile"] == "Manueller Encoder (NVENC)"
    assert any("Encoder/Skalierung = NVENC, CQ 20, 1080p" in reason for reason in rows[0]["decision_reasons"])
def test_batch_reserves_unique_outputs_and_probes_shared_folders_once(tmp_path, monkeypatch):
    from dragontools.core import batch_preflight_storage as storage

    sources = [tmp_path / name for name in ("Folge.mkv", "Folge.mp4", "Weitere.mkv")]
    for path in sources:
        path.write_bytes(b"fixture")
    target = tmp_path / "NAS"
    target.mkdir()
    writes, free = [], []
    monkeypatch.setattr(storage, "_can_write_probe", lambda path: (writes.append(path) or True, None))
    monkeypatch.setattr(storage, "_disk_free", lambda path: free.append(path) or 10**10)

    def preview(path, **_kwargs):
        codec = "h264" if Path(path).stem == "Weitere" else "h265"
        return _base_preview(target_container="mkv", target_codec=codec, move={"planned_target": str(target)})

    rows = build_batch_preflight_rows([str(path) for path in sources], preview_builder=preview, filesystem_checks=True)
    assert [Path(row["filesystem"]["output_path"]).name for row in rows] == [
        "Folge_H265.mkv", "Folge_H265_1.mkv", "Weitere_H264.mkv",
    ]
    assert writes == free == [tmp_path, target]
