from pathlib import Path
from types import SimpleNamespace

import pytest

from dragontools.core.quality_tester import quality_run_from_dict
from dragontools.worker.dv_encode_command import build_dv_encode_command
from dragontools.worker.dv_runtime_models import DVEncoderConfig, DVTempState
from dragontools.worker.encoder_args import _vid_args
from dragontools.worker.hdr10_optimization import prepare_hdr10_optimization
from dragontools.worker.hdrplus_encode_service import HDRPlusEncodeService
from dragontools.worker.hdrplus_runtime_models import HDRPlusEncoderConfig
from dragontools.worker.quality_test_service import QualityTestService
from dragontools.worker.standard_pipeline_runner import StandardPipelineRunner
from dragontools.tests.test_hdr10_color_standard import (
    _media_info, _plan_service, _standard_request, _StreamArgs,
)


def _params(args):
    return args[args.index('-x265-params') + 1].split(':') if '-x265-params' in args else []


@pytest.mark.parametrize(('transfer', 'primaries', 'matrix', 'expected'), [
    ('smpte2084', 'bt2020', 'bt2020nc', True),
    ('pq', 'bt2020', 'bt2020nc', True),
    ('PQ', 'BT.2020', 'BT.2020 non-constant', True),
    ('PQ', 'BT.2020', 'BT.2020 constant', False),
    ('arib-std-b67', 'bt2020', 'bt2020nc', False),
    ('hlg', 'bt2020', 'bt2020nc', False),
    ('bt709', 'bt709', 'bt709', False),
    ('bt709', 'bt2020', 'bt2020nc', False),
    ('smpte2084', 'bt709', 'bt2020nc', False),
    ('smpte2084', None, 'bt2020nc', False),
    (None, 'bt2020', 'bt2020nc', False),
    ('smpte2084', 'bt2020', None, False),
    ('smpte2084', 'bt2020', 'ictcp', False),
])
def test_only_confirmed_pq_bt2020_pixels_enable_optimization(transfer, primaries, matrix, expected):
    media = SimpleNamespace(primary_video=SimpleNamespace(
        color_transfer=transfer, color_primaries=primaries, color_space=matrix))
    options = {'encoder': 'cpu', '_force_hdr10_vui': True}
    resolved = prepare_hdr10_optimization('h265', options, media)
    assert ('hdr10-opt=1' in _params(_vid_args('h265', 22, 'medium', resolved))) is expected
    assert '_hdr10_opt_eligible' not in options


@pytest.mark.parametrize('disabled', [False, 'false', '0', 0])
def test_checkbox_off_wins_even_after_real_conversion(disabled):
    resolved = prepare_hdr10_optimization('h265', {'hdr10_opt': disabled}, normalized_to_pq=True)
    assert 'hdr10-opt=1' not in _params(_vid_args('h265', 22, 'medium', resolved))


@pytest.mark.parametrize(('codec', 'encoder'), [
    ('h264', 'cpu'), ('av1', 'cpu'), ('h265', 'nvenc'), ('h265', 'qsv'), ('h265', 'amf')])
def test_other_codecs_and_encoders_never_receive_x265_hdr10_opt(codec, encoder):
    preset = '6' if codec == 'av1' else 'medium'
    options = prepare_hdr10_optimization(codec, {'encoder': encoder}, normalized_to_pq=True)
    assert not any('hdr10-opt' in str(a) for a in _vid_args(codec, 22, preset, options))


def test_real_conversion_can_enable_hlg_but_retagging_cannot():
    hlg = _media_info()
    hlg.primary_video.color_transfer = 'arib-std-b67'
    for converted in (False, True):
        options = prepare_hdr10_optimization('h265', {'_force_hdr10_vui': True}, hlg, normalized_to_pq=converted)
        assert options['_hdr10_opt_eligible'] is converted


def test_sdr_file_does_not_inherit_eligibility_from_previous_hdr_job():
    first = prepare_hdr10_optimization('h265', {}, _media_info())
    second = prepare_hdr10_optimization('h265', first, _media_info(hdr_format=None))
    assert first['_hdr10_opt_eligible'] is True
    assert second['_hdr10_opt_eligible'] is False


def test_metadata_flag_alone_does_not_enable_encoder_boundary():
    assert 'hdr10-opt=1' not in _params(_vid_args('h265', 22, 'medium', {'_force_hdr10_vui': True}))


@pytest.mark.parametrize('enabled', [True, False])
def test_standard_pipeline_resolves_hdr_policy_per_file(enabled):
    commands, logs = [], []
    runner = StandardPipelineRunner(
        tools=SimpleNamespace(ffmpeg='ffmpeg'), codec='h265', crf=22, preset='medium',
        encoder_options={}, progress_runner=lambda cmd, *_: commands.append(cmd) or 0, log=logs.append)
    media = _media_info()
    options = {'encoder': 'cpu', 'hdr10_opt': enabled, 'bf': 8, 'rc_lookahead': 40}
    plan = _plan_service(_StreamArgs()).prepare_encode_plan(
        'in.mkv', 'out.mkv', media, 'standard', 'mkv', {}, encoder_options=options)
    ctx = SimpleNamespace(input_path='in.mkv', output_path='out.mkv', container='mkv',
                          duration_ms=1000, analysis=media, plan=plan)
    assert runner.execute(_standard_request(ctx, encoder_options=options)).success
    assert ('hdr10-opt=1' in _params(commands[0])) is enabled
    assert not any(p.startswith('aq-mode=') for p in _params(commands[0]))
    assert 'rc-lookahead=40' in _params(commands[0])
    assert any('HDR10-Optimierung' in line for line in logs)


@pytest.mark.parametrize(('matrix', 'coefficients', 'expected'), [
    ('YUV', 'BT.2020 non-constant', True),
    ('YUV', None, False),
    ('YUV', 'BT.2020 constant', False),
    ('ictcp', 'BT.2020 non-constant', False),
])
def test_dv_encode_uses_matrix_coefficients_for_mediainfo_pixel_family(matrix, coefficients, expected):
    media = _media_info(dv_profile=8)
    media.primary_video.color_transfer = 'PQ'
    media.primary_video.color_primaries = 'BT.2020'
    media.primary_video.color_space = matrix
    media.matrix_coefficients = coefficients
    plan = build_dv_encode_command(
        ffmpeg_path='ffmpeg', encoder_config=DVEncoderConfig('h265', 22, 'medium', {}),
        input_path='in.mkv', output_hevc=Path('out.hevc'), vf_args=[], profile_major=8,
        media_info=media)
    assert ('hdr10-opt=1' in _params(plan.command)) is expected


@pytest.mark.parametrize(('profile', 'transfer', 'expected'), [
    (5, 'bt709', True), (7, 'smpte2084', True), (8, 'smpte2084', True),
    (8, 'arib-std-b67', False), (8, None, False)])
def test_dv_encode_uses_pixels_not_just_rpu_profile(profile, transfer, expected):
    media = _media_info(dv_profile=profile)
    media.primary_video.color_transfer = transfer
    media.transfer_characteristics = transfer
    plan = build_dv_encode_command(
        ffmpeg_path='ffmpeg', encoder_config=DVEncoderConfig('h265', 22, 'medium', {}),
        input_path='in.mkv', output_hevc=Path('out.hevc'), vf_args=[], profile_major=profile,
        media_info=media)
    assert ('hdr10-opt=1' in _params(plan.command)) is expected
    assert plan.uses_libplacebo is (profile == 5)


def test_dv5_standard_plan_marks_actual_libplacebo_conversion():
    media = _media_info(dv_profile=5)
    plan = _plan_service(_StreamArgs()).prepare_encode_plan('in.mkv', 'out.mkv', media, 'standard', 'mkv', {})
    assert plan.encoder_options['_hdr10_pixels_normalized'] is True
    assert 'libplacebo=' in ' '.join(plan.vf_args)


@pytest.mark.parametrize('enabled', [True, False])
def test_hdr10plus_pipeline_passes_opt_without_losing_existing_vui(tmp_path, enabled):
    commands = []
    output = tmp_path / 'encoded.hevc'
    def run(cmd, *_):
        commands.append(cmd)
        output.write_bytes(b'x' * 2048)
        return 0
    service = HDRPlusEncodeService(
        ffmpeg_path='ffmpeg', progress_runner=SimpleNamespace(probe_ms=lambda _: 1000, run_p=run),
        log=lambda *_: None, temp_state=DVTempState())
    encoder = HDRPlusEncoderConfig.create(codec='h265', crf=22, preset='medium',
                                         encoder_options={'encoder': 'cpu', 'hdr10_opt': enabled})
    assert service.encode(input_path='in.mkv', encoded_hevc=output, stream_donor=tmp_path / 'donor.mkv',
                          vf_args=[], audio_args=['-an'], audio_input_args=[], subtitle_args=['-sn'],
                          media_info=_media_info(hdr_format='hdr10plus'), encoder=encoder)
    assert ('hdr10-opt=1' in _params(commands[0])) is enabled
    assert 'hdr10=1' in _params(commands[0])


def test_quality_samples_use_same_rule_and_respect_manual_pixel_override():
    run = quality_run_from_dict({'codec': 'h265', 'encoder': 'cpu', 'quality': 22, 'preset': 'medium'})
    assert 'hdr10-opt=1' in _params(QualityTestService.video_args(run, _media_info()))
    run.extra_args = '-pix_fmt yuv420p'
    assert 'hdr10-opt=1' not in _params(QualityTestService.video_args(run, _media_info()))


def test_dv5_metadata_is_not_proof_of_hdr10_pixels():
    assert not prepare_hdr10_optimization('h265', {}, _media_info(dv_profile=5))['_hdr10_opt_eligible']
    probe = {'streams': [{'codec_type': 'video', 'color_primaries': 'bt2020',
                         'color_transfer': 'smpte2084', 'color_space': 'bt2020nc',
                         'side_data_list': [{'side_data_type': 'DOVI configuration record', 'dv_profile': 5}]}]}
    assert not prepare_hdr10_optimization('h265', {}, probe)['_hdr10_opt_eligible']


def test_settings_roundtrip_defaults_profiles_and_reset():
    from dragontools.gui.encoder_settings_controller import EncoderSettingsController
    from dragontools.gui.encoder_settings_state import EncoderSettingsState
    from dragontools.tests.test_encoder_settings_shutdown import _widgets, _Settings
    settings = _Settings()
    def controller():
        widgets = _widgets()
        widgets.encoder_combo.setCurrentIndex(0)
        return EncoderSettingsController(
            default_codec='h265', settings=settings, state=EncoderSettingsState(),
            ui=SimpleNamespace(widgets=widgets), profile_service=SimpleNamespace(),
            log=lambda *_: None, resolve_best_encoder=lambda: 'cpu')
    first = controller()
    first.load_encoder_settings()
    assert first._ui.widgets.x265_hdr10_opt.isChecked()
    first._ui.widgets.x265_hdr10_opt.setChecked(False)
    first.save_encoder_settings()
    second = controller()
    second.load_encoder_settings()
    assert second.collect_enc_opts()['hdr10_opt'] is False
    second.apply_profile_to_ui({'codec': 'h265', 'encoder_options': {'encoder': 'cpu', 'hdr10_opt': True}})
    assert second.collect_enc_opts()['hdr10_opt'] is True
    second.apply_profile_to_ui({'codec': 'h265', 'encoder_options': {'encoder': 'cpu', 'hdr10_opt': False}})
    assert second.collect_enc_opts()['hdr10_opt'] is False
    second.reset_to_defaults()
    assert settings.store['encoder/h265/x265_hdr10_opt'] is True


def test_real_qt_checkbox_and_per_file_override_roundtrip(qtbot):
    from dragontools.gui.encoder_settings_ui import EncoderSettingsUI
    from dragontools.gui.convert_widget_encoder_controls import EncoderOverrideControls
    from PyQt6.QtWidgets import QWidget
    ui = EncoderSettingsUI(default_codec='h265')
    panel = ui.build_x265_panel()
    qtbot.addWidget(panel)
    checkbox = ui.widgets.x265_hdr10_opt
    assert checkbox.isChecked()
    assert panel.layout().getItemPosition(panel.layout().indexOf(checkbox))[:2] == (4, 3)
    parent = QWidget()
    qtbot.addWidget(parent)
    helper = EncoderOverrideControls('h265')
    controls = helper.create(parent)
    helper.load_snapshot(controls, {'encoder': 'cpu', 'encoder_options': {'hdr10_opt': False}})
    assert helper.collect(controls)['encoder_options']['hdr10_opt'] is False
    helper.load_snapshot(controls, {'encoder': 'cpu', 'encoder_options': {}})
    assert helper.collect(controls)['encoder_options']['hdr10_opt'] is True


def test_quality_dialog_retains_checkbox(qtbot):
    from dragontools.gui.quality_tester_run_dialog import _QualityRunDialog
    dialog = _QualityRunDialog({'codec': 'h265', 'encoder': 'cpu', 'encoder_options': {'hdr10_opt': False}})
    qtbot.addWidget(dialog)
    assert dialog.values()['encoder_options']['hdr10_opt'] is False


def test_checkbox_signal_persists_false_to_real_qsettings(qtbot, tmp_path):
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QCheckBox
    from dragontools.gui.encoder_settings_controller import EncoderSettingsController
    from dragontools.gui.encoder_settings_state import EncoderSettingsState
    from dragontools.tests.test_encoder_settings_shutdown import _widgets
    settings_path = str(tmp_path / 'encoder.ini')
    settings = QSettings(settings_path, QSettings.Format.IniFormat)
    widgets = _widgets()
    widgets.encoder_combo.setCurrentIndex(0)
    widgets.x265_hdr10_opt = QCheckBox()
    widgets.x265_hdr10_opt.setChecked(True)
    qtbot.addWidget(widgets.x265_hdr10_opt)
    controller = EncoderSettingsController(
        default_codec='h265', settings=settings, state=EncoderSettingsState(),
        ui=SimpleNamespace(widgets=widgets), profile_service=SimpleNamespace(),
        log=lambda *_: None, resolve_best_encoder=lambda: 'cpu')
    controller.connect_encoder_settings_signals()
    widgets.x265_hdr10_opt.setChecked(False)
    reopened = QSettings(settings_path, QSettings.Format.IniFormat)
    assert reopened.value('encoder/h265/x265_hdr10_opt', True, type=bool) is False
