from pathlib import Path
from types import SimpleNamespace

import importlib.util

import pytest

from dragontools.core.settings import (
    SET_KEY_NFO_ENABLED,
    SET_KEY_TRICKPLAY_ENABLED,
)
from dragontools.worker.workflow_services import WorkflowConfig, WorkflowServices
from dragontools.worker.workflow_pipeline_executor import WorkflowPipelineExecutor
from dragontools.worker.workflow_models import PipelineExecutionRequest, PipelineExecutionResult


HAS_PYQT6 = importlib.util.find_spec("PyQt6") is not None


class _FakeSettings:
    def __init__(self, values=None):
        self._values = dict(values or {})

    def value(self, key, default=None, type=None):
        value = self._values.get(key, default)
        if type is bool:
            return bool(value)
        return value


def _queue_owner(*, overrides=None, preflight_rows=None, settings=None):
    from dragontools.gui.convert_widget_queue_actions import ConvertWidgetQueueActionsMixin

    owner = ConvertWidgetQueueActionsMixin()
    owner._state = SimpleNamespace(
        file_overrides=dict(overrides or {}),
        preflight_rows_by_path=dict(preflight_rows or {}),
    )
    owner.settings = settings or _FakeSettings()
    return owner


def test_workflow_effective_strip_only_uses_per_file_override():
    svc = WorkflowServices.__new__(WorkflowServices)
    svc._config = WorkflowConfig(
        codec="h265",
        crf=23,
        preset="medium",
        scale_mode="original",
        encoder_options={},
        strip_only=False,
    )

    assert svc._effective_strip_only({"processing_mode": "strip_only"}) is True
    assert svc._effective_strip_only({"processing_mode": "auto"}) is False


@pytest.mark.parametrize(
    ("global_strip_only", "file_mode", "expected_strip_only"),
    [(False, "auto", False), (True, "auto", True), (False, "strip_only", True)],
)
def test_strip_only_preview_matches_converter_mode_and_output(
    tmp_path, qtbot, monkeypatch, global_strip_only, file_mode, expected_strip_only,
):
    from PyQt6.QtWidgets import QCheckBox, QComboBox, QSpinBox

    from dragontools.core import rules_preview
    from dragontools.core.batch_preflight import build_batch_preflight_rows
    from dragontools.core.models import AudioStream, MediaInfo, SubtitleStream, VideoStream
    from dragontools.gui.convert_widget_queue_context_actions import ConvertWidgetQueueContextActionsMixin
    from dragontools.gui.media_info_text_builder import build_media_info_text
    from dragontools.worker.workflow_planning_service import WorkflowPlanningService

    source = tmp_path / "source.mkv"
    source.write_bytes(b"synthetic media")
    path = str(source)
    override = {
        "processing_mode": file_mode,
        "audio_mode": "custom",
        "audio_tracks": [{"index": 1, "action": "copy"}],
        "subtitle_mode": "custom",
        "subtitle_tracks": [{"index": 2, "burn_in": True}],
    }
    media = MediaInfo(
        path, [AudioStream(1, "deu", False, None, "eac3", 6)],
        [SubtitleStream(2, "deu", True, None, "subrip")],
        [VideoStream(0, "hevc", 1920, 1080)], duration_s=60,
    )
    owner = ConvertWidgetQueueContextActionsMixin()
    owner.strip_cb, owner.autocrop_cb = QCheckBox(), QCheckBox()
    owner.scale_combo, owner.preset_combo, owner.crf_spin = QComboBox(), QComboBox(), QSpinBox()
    for widget in (owner.strip_cb, owner.autocrop_cb, owner.scale_combo, owner.preset_combo, owner.crf_spin):
        qtbot.addWidget(widget)
    owner.strip_cb.setChecked(global_strip_only)
    owner.autocrop_cb.setChecked(True)
    owner.scale_combo.addItem("720p")
    owner.preset_combo.addItem("fast")
    owner.crf_spin.setValue(23)
    owner.settings = _FakeSettings()
    owner._state = SimpleNamespace(file_overrides={path: override})
    owner._enc_settings = SimpleNamespace(collect_enc_opts=lambda: {"encoder": "qsv", "video_peak_kbps": 2500})
    options = owner.rule_test_preview_options(probe_generator=False)
    monkeypatch.setattr(rules_preview, "analyze_media", lambda *_args: media)
    row, = build_batch_preflight_rows(
        [path], codec="h264", file_overrides={path: override}, filesystem_checks=True,
        tools=SimpleNamespace(ffprobe=""), preview_options=options,
    )
    preview = row["preview"]
    workflow = SimpleNamespace(
        _config=WorkflowConfig("h264", 23, "fast", "720p", {}, global_strip_only),
    )
    assert WorkflowPlanningService.effective_strip_only(workflow, override) == expected_strip_only
    assert preview["strip_only"] == expected_strip_only
    assert override["processing_mode"] == preview["overrides"]["processing_mode"] == file_mode
    sub_preview = preview["subtitles"]
    info = build_media_info_text(
        path, mi=media, file_override=override, planned_target=None,
        subtitle_rules={}, codec="h264", preview_options=options,
    )

    if expected_strip_only:
        assert row["pipeline"] == "Strip-Only (Video-Copy) -> .mkv"
        assert row["filesystem"]["final_output_path"] == str(tmp_path / "source_H265.mkv")
        assert not preview["video_rate_error"] and not preview["video_rate_details"]
        assert preview["target_video"]["resolution"] == "1920x1080"
        assert not preview["target_video"]["autocrop_pending"]
        assert sub_preview["burn_in_skipped"] and not sub_preview["burn_in"]
        assert [stream["index"] for stream in sub_preview["stream_copy_candidates"]] == [2]
        assert any("Burn-In ist nicht möglich" in warning for warning in row["warnings"])
        assert "Verarbeitung:   Strip-Only" in info
        assert "Endauflösung:   1920x1080" in info
        assert "Burn-In:        Nein (Strip-Only)" in info
    else:
        assert "CPU und NVENC" in preview["video_rate_error"]
        assert row["severity"] == "error"
        assert preview["target_video"]["resolution"] == "1280x720"
        assert preview["target_video"]["autocrop_pending"]
        assert sub_preview["burn_in"]
        assert "Verarbeitung:   Auto" in info


def test_workflow_pipeline_executor_uses_strip_runner_for_per_file_strip_only():
    calls = []

    class _Pipeline:
        def execute(self, _request):
            raise AssertionError("Strip-only darf keine Encode-Pipeline aufrufen")

    temp_state = SimpleNamespace(
        reset_diagnostics=lambda: None,
        failure_reason="",
        failure_stage="",
        stderr="",
        last_tool="",
        last_command="",
    )
    executor = WorkflowPipelineExecutor(
        standard_pipeline=_Pipeline(),
        strip_runner=lambda *args: calls.append(args) or True,
        dv_pipeline=_Pipeline(),
        hdrplus_pipeline=_Pipeline(),
        temp_state=temp_state,
    )
    analysis = SimpleNamespace()
    request = PipelineExecutionRequest(
        pipeline="standard",
        input_path="in.mkv",
        output_path="out.mkv",
        container="mkv",
        media_info=analysis,
        plan=None,
        override={"processing_mode": "strip_only"},
        strip_only=True,
        duration_ms=None,
        codec="h265",
        crf=23,
        preset="medium",
        encoder_options={},
    )

    result = executor.execute(request)

    assert result == PipelineExecutionResult.succeeded()
    assert calls == [("in.mkv", "out.mkv", analysis, {"processing_mode": "strip_only"}, "mkv")]


@pytest.mark.skipif(not HAS_PYQT6, reason="PyQt6 wird fuer den GUI-Queue-Mixin benoetigt")
def test_queue_label_shows_processing_badge_from_override():
    path = r"C:\in\film.mkv"
    owner = _queue_owner(overrides={path: {"processing_mode": "strip_only"}})

    assert owner._override_label_text(path).endswith("[Verarbeitung: Strip-Only]")


@pytest.mark.skipif(not HAS_PYQT6, reason="PyQt6 wird fuer den GUI-Queue-Mixin benoetigt")
def test_queue_label_shows_pipeline_and_postprocess_badges_from_cache():
    path = r"C:\in\film.mkv"
    owner = _queue_owner(
        preflight_rows={path: {"preview": {"pipeline": "dv"}}},
        settings=_FakeSettings({
            SET_KEY_NFO_ENABLED: True,
            SET_KEY_TRICKPLAY_ENABLED: False,
        }),
    )

    label = owner._override_label_text(path)

    assert "[Encode: DV, Postprocessing: NFO danach]" in label


@pytest.mark.skipif(not HAS_PYQT6, reason="PyQt6 wird fuer den GUI-Queue-Mixin benoetigt")
def test_queue_label_shows_dv_hdr10plus_and_named_postprocess_badges():
    path = r"C:\in\film.mkv"
    owner = _queue_owner(
        preflight_rows={
            path: {
                "preview": {
                    "pipeline": "dv",
                    "video": {"has_dv": True, "has_hdr10plus": True},
                    "effective_preserve_dv": True,
                    "effective_preserve_hdrplus": True,
                }
            }
        },
        settings=_FakeSettings({
            SET_KEY_NFO_ENABLED: True,
            SET_KEY_TRICKPLAY_ENABLED: True,
        }),
    )

    label = owner._override_label_text(path)

    assert "[Encode: DV + HDR10+, Postprocessing: NFO danach + Trickplay]" in label


@pytest.mark.skipif(not HAS_PYQT6, reason="PyQt6 wird fuer den GUI-Queue-Mixin benoetigt")
def test_strip_only_toggle_applies_to_all_selected_paths():
    from dragontools.gui.convert_widget_queue_override_actions import ConvertWidgetQueueOverrideActionsMixin

    first = r"C:\in\a.mkv"
    second = r"C:\in\b.mkv"
    owner = ConvertWidgetQueueOverrideActionsMixin()
    owner._state = SimpleNamespace(
        file_overrides={},
        preflight_rows_by_path={first: {}, second: {}},
        thread=None,
    )
    owner._guard_queue_edit_allowed = lambda *_args: True
    owner._controller = SimpleNamespace()
    owner.update_queue_label = lambda _path: None
    owner._log = lambda *_args: None

    owner._toggle_strip_only((first, second))
    assert owner._state.file_overrides[first]["processing_mode"] == "strip_only"
    assert owner._state.file_overrides[second]["processing_mode"] == "strip_only"
    assert owner._state.preflight_rows_by_path == {}

    owner._toggle_strip_only((first, second))
    assert "processing_mode" not in owner._state.file_overrides[first]
    assert "processing_mode" not in owner._state.file_overrides[second]


def test_strip_only_context_menu_uses_current_multi_selection():
    source = (
        Path(__file__).resolve().parents[1]
        / "gui"
        / "convert_widget_queue_context_actions.py"
    ).read_text(encoding="utf-8")

    assert "Strip-Only für Auswahl" in source
    assert "self._toggle_strip_only(paths)" in source
    assert "Nur diese Datei Strip-Only" not in source


def test_live_move_only_context_marks_waiting_selection_and_protects_active_file(qtbot, monkeypatch):
    from unittest.mock import Mock

    from PyQt6.QtWidgets import QMenu, QMessageBox, QPushButton, QWidget
    from dragontools.gui.convert_widget_file_queue import FileListWidget
    from dragontools.gui.convert_widget_queue_context_actions import ConvertWidgetQueueContextActionsMixin
    from dragontools.gui.convert_widget_queue_override_actions import ConvertWidgetQueueOverrideActionsMixin
    from dragontools.gui.convert_widget_queue_target_actions import ConvertWidgetQueueTargetActionsMixin

    class Owner(ConvertWidgetQueueContextActionsMixin, ConvertWidgetQueueOverrideActionsMixin,
                ConvertWidgetQueueTargetActionsMixin, QWidget):
        pass

    owner = Owner()
    qtbot.addWidget(owner)
    paths = [r"C:\in\one.mkv", r"C:\in\two.mkv", r"C:\in\active.mkv"]
    rows = FileListWidget(owner)
    for path in paths:
        rows.add_path(path)
    for index in range(rows.count()):
        rows.item(index).setSelected(True)
    rows.resize(600, 200)
    rows.show()
    button = QPushButton(owner)
    button.setEnabled(False)
    worker = SimpleNamespace(update_override=Mock(side_effect=lambda path, _: path != paths[-1]))
    owner._ui = SimpleNamespace(file_list=rows, move_only_btn=button)
    owner._state = SimpleNamespace(thread=worker, file_overrides={})
    owner._controller = SimpleNamespace(is_file_active=lambda path: path == paths[-1], active_worker=lambda: worker)
    owner._is_queue_blocking_move_active = lambda: False
    owner._guard_queue_edit_allowed = lambda _: True
    owner.update_queue_label = Mock()
    owner._log = Mock()
    owner._refresh_queue_window = Mock()
    monkeypatch.setattr(QMessageBox, "warning", Mock())

    def pick(menu, _):
        action = next(item for item in menu.actions() if item.text().startswith("🚚 Nur verschieben"))
        assert action.isEnabled() and action.isCheckable()
        action.trigger()

    monkeypatch.setattr(QMenu, "exec", pick)
    owner._ctx_menu(rows.visualItemRect(rows.item(0)).center())
    assert owner._state.file_overrides == {path: {"processing_mode": "move_only"} for path in paths[:2]}
