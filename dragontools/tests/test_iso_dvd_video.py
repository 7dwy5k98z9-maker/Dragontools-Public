import json
from types import SimpleNamespace
from unittest.mock import Mock

from dragontools.worker import iso_dvd_video
from dragontools.worker.iso_input_processor import ISOInputProcessor
from dragontools.worker.iso_models import dvd_fallback_title_id


def test_scan_skips_padding_reads_dvd_chapters_and_stops_at_end(tmp_path, monkeypatch):
    source = tmp_path / "disc.iso"
    calls = []

    def run(command, **_kwargs):
        assert command[command.index("-f") + 1] == "dvdvideo"
        title = int(command[command.index("-title") + 1])
        calls.append(title)
        if title != 2:
            message = "Title 1, PGC 1 looks empty" if title == 1 else "Title 3 not found"
            return SimpleNamespace(aborted=False, timed_out=False, returncode=1, stderr=message)
        payload = {"format": {"duration": "4604.000"}, "chapters": [{"id": 1}],
                   "streams": [{"codec_type": "video"}]}
        return SimpleNamespace(aborted=False, timed_out=False, returncode=0, stdout=json.dumps(payload))

    monkeypatch.setattr(iso_dvd_video, "run_tool", run)
    titles, error = iso_dvd_video.scan_dvd_titles(source, ffprobe="ffprobe", worker=None)

    assert error is None and calls == [1, 2, 3]
    assert titles == [{"id": dvd_fallback_title_id(2), "duration": 4604, "size": 0,
                       "name": "DVD-Titel 2", "chapters": 1}]


def test_explicit_dvd_selection_never_runs_makemkv(tmp_path):
    path = str(tmp_path / "disc.iso")
    selected = dvd_fallback_title_id(9)
    host = SimpleNamespace(
        scan_only=False, output_dir=str(tmp_path), selected_titles={path: [selected]},
        ffmpeg_fallback=True, detect_iso_type=lambda _: "iso", start_file_log=Mock(), reset_scan_error=Mock(),
        makemkv_available=Mock(return_value=True), scan_titles=Mock(), log_message=Mock(),
        file_progress=SimpleNamespace(emit=Mock()), file_result=SimpleNamespace(emit=Mock()),
        scan_ffmpeg_fallback_titles=lambda _: [{"id": selected, "duration": 4604}],
        extract_ffmpeg_dvd_titles=Mock(return_value=True),
    )
    ISOInputProcessor(host).process(path, 1)

    host.scan_titles.assert_not_called()
    host.extract_ffmpeg_dvd_titles.assert_called_once_with(path, [selected], str(tmp_path))
    assert host.file_result.emit.call_args.args[1] is True
