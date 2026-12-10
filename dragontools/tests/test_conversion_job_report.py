from pathlib import Path

import pytest

from dragontools.core.conversion_job_report import record_packet_scan, record_tool_start
from dragontools.core.transaction_identity import path_receipt
from dragontools.worker.workflow_engine import ConversionWorkflowRunner


@pytest.mark.parametrize("fails", [False, True])
def test_report_measures_only_reached_phases_and_keeps_job_outcome(tmp_path, fails):
    source = tmp_path / "source.mkv"
    source.write_bytes(b"data")
    messages = []
    records = []

    class Services:
        def analyze(self, ctx):
            record_tool_start(["ffprobe.exe"])

        def build_plan(self, ctx, override):
            pass

        def process(self, ctx, override):
            record_tool_start(["ffmpeg.exe"])
            if fails:
                raise RuntimeError("Tool fehlgeschlagen")

        def verify(self, ctx):
            record_packet_scan()
            ctx.duration_repair_attempted = True
            ctx.duration_repair_method = "remux"

        def replace(self, ctx):
            path_receipt(Path(ctx.input_path))

        def finalize(self, ctx):
            assert ctx.success

        def fail(self, ctx, reason, traceback):
            assert reason == "Tool fehlgeschlagen"

        def cleanup(self, ctx):
            pass

    runner = ConversionWorkflowRunner(
        Services(), replace_original=False, report_callback=messages.append,
        report_record_callback=lambda path, result: records.append((path, result)),
    )
    assert runner.run(str(source), {}) is not fails
    report, = messages
    (path, record), = records
    assert path == str(source)
    assert record["tools"] == {"ffprobe": 1, "ffmpeg": 1}
    assert record["content_reads"] == int(not fails)
    assert record["packet_scans"] == int(not fails)
    assert source.name in report and str(source.parent) not in report
    assert "Analyse " in report and "Verarbeitung " in report and "Aufräumen " in report
    assert "ffmpeg ×1, ffprobe ×1" in report
    if fails:
        assert "[Fehler]" in report
        assert "Ausgabeprüfung" not in report and "Dateiübernahme" not in report
        assert "Datei-SHA-Lesungen 0 (0 Byte)" in report
        assert record["content_by_phase"] == {}
    else:
        assert "[Erfolgreich]" in report
        assert "Datei-SHA-Lesungen 1 (4 Byte)" in report
        assert "Dateiübernahme 1× / 4 Byte" in report
        assert record["content_by_phase"] == {"Dateiübernahme": {"reads": 1, "bytes": 4}}
        assert "Paket-SHA-Scans 1" in report and "Laufzeitreparatur remux" in report
