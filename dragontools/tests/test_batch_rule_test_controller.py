from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QPushButton, QWidget

from dragontools.core.models import MediaInfo, VideoStream
from dragontools.gui.batch_rule_test_controller import BatchRuleTestController
from dragontools.gui.convert_widget_queue_context_actions import ConvertWidgetQueueContextActionsMixin
from dragontools.worker import batch_rule_test


class SimulatorOwner(ConvertWidgetQueueContextActionsMixin, QWidget):
    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.file_list = SimpleNamespace(get_paths=lambda: self.paths)
        self.default_codec = "h265"
        self.tools = SimpleNamespace(ffprobe="")
        self._state = SimpleNamespace(file_overrides={}, planned_targets={})
        self.over_cb = QCheckBox(self)
        self.encoder_options = {"encoder": "cpu"}
        self._rule_test = BatchRuleTestController(self)
        self._rule_test._show_result = Mock()
        self._log = Mock()

    def get_subtitle_rules(self):
        return {}

    def rule_test_preview_options(self, *, probe_generator):
        assert not probe_generator
        return {"default_encoder_options": self.encoder_options}


def _video(path):
    return MediaInfo(path, [], [], [VideoStream(0, "hevc", 1920, 1080)], duration_s=60)


def test_batch_simulator_keeps_order_and_ui_responsive_with_slow_source(tmp_path, qtbot, monkeypatch):
    paths = [tmp_path / f"{index:03d}.mkv" for index in range(100)]
    for path in paths:
        path.write_bytes(b"synthetic")
    owner = SimulatorOwner(list(map(str, paths)))
    qtbot.addWidget(owner)
    original_order = owner.paths[:]
    entered, release = Event(), Event()
    ticks = []

    def analyze(path, _tools):
        if path == original_order[0]:
            entered.set()
            assert release.wait(5)
        return _video(path)

    monkeypatch.setattr(batch_rule_test, "analyze_source_media", analyze)
    owner.show_batch_rule_test()
    worker, = owner._rule_test.workers_for_shutdown()
    try:
        qtbot.waitUntil(entered.is_set)
        QTimer.singleShot(0, lambda: ticks.append(True))
        qtbot.waitUntil(lambda: bool(ticks))
        assert owner._rule_test._progress.maximum() == 100
        owner.paths.reverse()
        owner.encoder_options.update(encoder="qsv", video_peak_kbps=2500)
    finally:
        release.set()
        assert worker.wait(5000)
    qtbot.waitUntil(lambda: owner._rule_test._show_result.called)
    rows, _title, _enqueue = owner._rule_test._show_result.call_args.args
    assert [row["path"] for row in rows] == original_order
    assert all(not row["preview"]["video_rate_error"] for row in rows)


def test_cancelled_simulator_stops_before_next_file_and_hides_progress(tmp_path, qtbot, monkeypatch):
    owner = SimulatorOwner([str(tmp_path / name) for name in ("slow.mkv", "next.mkv")])
    qtbot.addWidget(owner)
    entered, release = Event(), Event()
    analyzed = []

    def analyze(path, _tools, *, is_cancelled):
        analyzed.append(path)
        entered.set()
        assert release.wait(5)
        assert is_cancelled()
        return _video(path)

    monkeypatch.setattr(batch_rule_test, "analyze_source_media", analyze)
    owner.show_batch_rule_test()
    worker, = owner._rule_test.workers_for_shutdown()
    try:
        qtbot.waitUntil(entered.is_set)
        owner._rule_test._progress.findChild(QPushButton).click()
        assert worker.abort_requested
        assert not owner._rule_test._progress.isVisible()
    finally:
        release.set()
        assert worker.wait(5000)
    qtbot.waitUntil(lambda: not owner._rule_test.workers_for_shutdown())
    assert analyzed == owner.paths[:1]
    owner._rule_test._show_result.assert_not_called()
