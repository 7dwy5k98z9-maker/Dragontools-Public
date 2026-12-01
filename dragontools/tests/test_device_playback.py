import pytest

from dragontools.core.batch_preflight_report import format_batch_preflight_report
from dragontools.core.device_playback import PLAYBACK_PROFILES, assess_source_playback, source_playback_details
from dragontools.core.models import AudioStream, MediaInfo, SubtitleStream, VideoStream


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
    audit.profile.setCurrentIndex(0)
    assert not dialog._table.isRowHidden(0)
