from dataclasses import replace

import pytest

from dragontools.core.batch_preflight_report import format_batch_preflight_report
from dragontools.core.device_playback import PLAYBACK_PROFILES, assess_source_playback, source_playback_details
from dragontools.core.models import AudioStream, MediaInfo, SubtitleStream, VideoStream
from dragontools.core.playback_profile_store import PlaybackProfileStore


def _playback(path="film.mp4", container="mov,mp4", codec="h264", audio="aac", subtitle="mov_text"):
    media = MediaInfo(
        path, [AudioStream(1, "deu", False, None, audio, 2)],
        [SubtitleStream(2, "deu", False, None, subtitle)],
        [VideoStream(0, codec, 1920, 1080, bit_depth=8)],
        container_format=container,
    )
    return source_playback_details(path, media)


@pytest.mark.parametrize("source, action", [
    ({}, "unknown"),
    (_playback(), "direct"),
    (_playback("film.mkv", "matroska,webm"), "remux"),
    (_playback(audio="dts"), "audio"),
    (_playback(subtitle="hdmv_pgs_subtitle"), "subtitles"),
    (_playback(codec="hevc"), "video"),
])
def test_device_profiles_classify_source_changes(source, action):
    result = assess_source_playback(source, PLAYBACK_PROFILES[0])
    assert result["action"] == action
    assert bool(result["details"]) is (action != "direct")


def test_hlg_is_not_treated_as_hdr10_by_profile():
    video = VideoStream(0, "hevc", 1920, 1080, bit_depth=10, hdr_format="hdr10", color_transfer="arib-std-b67")
    media = MediaInfo("film.mkv", [], [], [video], is_hdr=True, container_format="matroska,webm")
    result = assess_source_playback(source_playback_details("film.mkv", media), PLAYBACK_PROFILES[1])
    assert result["action"] == "video"


@pytest.mark.parametrize("hdr_format, metadata", [
    ("sdr", {}),
    ("hdr10", {"hdr_format": "hdr10"}),
    ("hlg", {"color_transfer": "arib-std-b67"}),
    ("hdr10plus", {"has_hdr10plus": True, "hdr_format": "hdr10"}),
    ("dolby_vision", {"has_dolby_vision": True, "hdr_format": "hdr10"}),
])
def test_custom_profile_compares_the_detected_picture_signal(hdr_format, metadata):
    video = VideoStream(0, "hevc", 1920, 1080, bit_depth=10, **metadata)
    media = MediaInfo("film.mkv", [], [], [video], container_format="matroska,webm")
    source = source_playback_details(media.path, media)
    matching = replace(PLAYBACK_PROFILES[1], hdr_formats=frozenset({hdr_format}))
    different = replace(matching, hdr_formats=frozenset({"hlg" if hdr_format == "sdr" else "sdr"}))
    assert assess_source_playback(source, matching) == {"action": "direct", "details": []}
    assert assess_source_playback(source, different)["action"] == "video"


def test_custom_profile_uses_video_stream_bitrate_and_rational_fps():
    video = VideoStream(0, "hevc", 1920, 1080, bit_depth=10, frame_rate="60000/1001", bitrate=12_000_000)
    media = MediaInfo("film.mkv", [], [], [video], container_format="matroska,webm", size_bytes=1_000_000_000)
    profile = replace(PLAYBACK_PROFILES[1], max_fps=59.94, max_video_bitrate_kbps=12_000)

    def assess():
        return assess_source_playback(source_playback_details(media.path, media), profile)

    assert assess()["action"] == "direct"
    video.frame_rate = "60/1"
    video.bitrate += 1
    result = assess()
    assert result["action"] == "video"
    assert any("Bildrate" in detail for detail in result["details"])
    assert any("Durchschnittsbitrate" in detail for detail in result["details"])
    video.frame_rate_mode = "VFR"
    video.frame_rate = "50/1"
    video.bitrate = None
    result = assess()
    assert result["action"] == "unknown"
    assert any("Spitzenbildrate" in detail for detail in result["details"])
    assert any("Durchschnittsbitrate" in detail and "fehlt" in detail for detail in result["details"])
    video.frame_rate = None
    assert "Bildrate für den Grenzwert fehlt." in assess()["details"]


def test_video_bitrate_metadata_uses_track_average_and_matroska_statistics():
    from dragontools.core.media_analyzer_video_streams import _build_video_streams

    track = {"BitRate_Nominal": "6000000", "OverallBitRate": "9000000"}
    stream = {"index": 0, "codec_name": "hevc", "avg_frame_rate": "24000/1001"}
    assert _build_video_streams([track], [stream], {}, [])[0].bitrate is None
    stream["tags"] = {"BPS": "2400000"}
    video = _build_video_streams([track], [stream], {}, [])[0]
    assert video.bitrate == 2_400_000
    assert video.frame_rate == "24000/1001"


def test_profiles_store_preserves_newer_edits_and_rejects_unreadable_data(tmp_path):
    first_store = PlaybackProfileStore(tmp_path / "device_profiles.json")
    second_store = PlaybackProfileStore(first_store.path)
    first = replace(PLAYBACK_PROFILES[0], key="custom_tv", label="Fernseher")
    second = replace(first, key="custom_player", label="Player")
    assert first_store.change(None, first) == (first,)
    assert second_store.change(None, second) == (first, second)
    edited = replace(first, max_fps=60)
    assert first_store.change(first, edited) == (edited, second)
    with pytest.raises(ValueError, match="inzwischen geändert"):
        second_store.change(first, None)
    with pytest.raises(ValueError, match="bereits verwendet"):
        second_store.change(second, replace(second, label="fernseher"))
    assert second_store.load() == (edited, second)
    unsupported = '{"format":"DragonToolsPlaybackProfiles","version":2,"profiles":[]}'
    first_store.path.write_text(unsupported, encoding="utf-8")
    with pytest.raises(ValueError, match="Unbekanntes Dateiformat"):
        second_store.change(edited, None)
    assert first_store.path.read_text(encoding="utf-8") == unsupported


def test_paired_formats_compare_source_and_planned_output(tmp_path):
    from dragontools.core.models import MediaInfo, VideoStream
    from dragontools.core.planned_playback import planned_playback_details
    from dragontools.core.rules_preview import build_rules_preview

    profile = replace(
        PLAYBACK_PROFILES[0], key="custom_paired", label="Kombinationen",
        containers=frozenset({"mkv", "mp4"}), video_codecs=frozenset({"av1", "h264"}),
        container_codec_pairs=frozenset({("mkv", "av1"), ("mp4", "h264")}),
    )
    store = PlaybackProfileStore(tmp_path / "device_profiles.json")
    store.change(None, profile)
    assert store.load() == (profile,)

    path = "movie.mp4"
    media = MediaInfo(path, [], [], [VideoStream(0, "av1", 1920, 1080, bit_depth=8)],
                      container_format="mov,mp4", duration_s=60)
    preview = build_rules_preview(path, codec="av1", media_info=media)
    source = assess_source_playback(preview["source_playback"], profile)
    assert source["action"] == "remux" and "MP4 / AV1" in source["details"][0]
    output = planned_playback_details(preview)
    assert output["container"] == "mkv" and output["video_codec"] == "av1"
    assert assess_source_playback(output, profile)["action"] == "direct"

    limited = replace(profile, max_video_bitrate_kbps=4000)
    result = assess_source_playback(output, limited)
    assert result["action"] == "unknown"
    assert "Video-Durchschnittsbitrate für den Grenzwert fehlt." in result["details"]


def test_simulator_creates_edits_reloads_and_deletes_custom_device_profile(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QMessageBox

    from dragontools.core import playback_profile_store
    from dragontools.gui.batch_preflight_dialog import BatchPreflightDialog
    from dragontools.gui.playback_profile_dialog import PlaybackProfileDialog

    monkeypatch.setattr(playback_profile_store, "app_documents_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    rows = [{"path": "film.mp4", "name": "film.mp4", "preview": {"source_playback": _playback()}}]
    simulator = BatchPreflightDialog(rows, read_only=True)
    qtbot.addWidget(simulator)
    simulator.show()
    audit = simulator._device_audit
    audit.profile.setCurrentIndex(1)

    def create():
        editor = QApplication.activeModalWidget()
        assert isinstance(editor, PlaybackProfileDialog)
        editor.accept()
        assert not editor.result()
        editor.name.setText("Fernseher")
        editor._lists["containers"].setText("mkv, MP4")
        editor._lists["video_codecs"].setText("H.264, H.265, AV1")
        editor._lists["subtitle_codecs"].setText("tx3g, srt")
        editor._pairs.setText("mkv/av1, mp4/h264")
        editor.accept()

    QTimer.singleShot(0, create)
    audit._manage.menu().actions()[0].trigger()
    assert warnings == ["Bitte einen Profilnamen eingeben."]
    profile = audit.profile.currentData()
    assert profile.containers == {"mkv", "mp4"}
    assert profile.video_codecs == {"h264", "hevc", "av1"}
    assert profile.subtitle_codecs == {"mov_text", "subrip"}
    assert profile.container_codec_pairs == {("mkv", "av1"), ("mp4", "h264")}
    assert audit.result_for(0)["status"] == "Entspricht dem Profil"

    def edit():
        editor = QApplication.activeModalWidget()
        assert isinstance(editor, PlaybackProfileDialog)
        editor.name.setText("Fernseher LAN")
        editor._limits["max_video_bitrate_kbps"].setValue(12_000)
        editor.accept()

    QTimer.singleShot(0, edit)
    audit._edit.trigger()
    assert audit.profile.currentData().key == profile.key
    assert audit.result_for(0)["status"] == "Manuell prüfen"
    assert "Geräteprofil Fernseher LAN" in format_batch_preflight_report(audit.report_rows())

    reopened = BatchPreflightDialog(rows, read_only=True)
    qtbot.addWidget(reopened)
    profiles = reopened._device_audit.profile
    index = next(i for i in range(profiles.count()) if getattr(profiles.itemData(i), "key", None) == profile.key)
    profiles.setCurrentIndex(index)
    assert reopened._device_audit.profile.currentData() == audit.profile.currentData()
    reopened._device_audit._delete.trigger()
    assert all(getattr(profiles.itemData(i), "key", None) != profile.key for i in range(profiles.count()))
    assert reopened._device_audit.result_for(0) is None
    assert PlaybackProfileStore().load() == ()


def test_read_only_simulator_filters_and_exports_all_device_results(qtbot):
    from dragontools.gui.batch_preflight_dialog import BatchPreflightDialog

    rows = [
        {"path": "film.mp4", "name": "film.mp4", "preview": {"source_playback": _playback()}},
        {"path": "other.mp4", "name": "other.mp4", "preview": {"source_playback": _playback(audio="dts")}},
    ]
    added = []

    def enqueue(paths):
        added.extend(paths)
        return paths

    dialog = BatchPreflightDialog(rows, read_only=True, enqueue_paths=enqueue)
    qtbot.addWidget(dialog)
    audit = dialog._device_audit
    audit.profile.setCurrentIndex(1)
    audit.filter.setCurrentIndex(audit.filter.findData("audio"))
    assert dialog._table.isRowHidden(0)
    assert not dialog._table.isRowHidden(1)
    assert "DTS" in dialog._detail.toPlainText()
    dialog._enqueue_selected()
    assert added == ["other.mp4"]
    report = format_batch_preflight_report(audit.report_rows())
    assert "Entspricht dem Profil" in report and "Audio anpassen" in report
    assert "device_playback" not in rows[0]
    assert "Geplante Ausgabe – Manuell prüfen" in report
    audit.profile.setCurrentIndex(0)
    assert not dialog._table.isRowHidden(0)
