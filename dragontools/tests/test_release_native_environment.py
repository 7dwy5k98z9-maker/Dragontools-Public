from pathlib import Path

import pytest

from extras.release_native_environment import (
    OPENSSL_NAMES, bundle_data_root, clean_search_path, select_native_inputs,
    snapshot_native_inputs, verify_native_bundle,
)


def inputs(tmp_path):
    windows = tmp_path / 'Windows'
    system = windows / 'System32'
    system.mkdir(parents=True)
    (system / 'ucrtbase.dll').write_bytes(b'system runtime')
    ssl = tmp_path / 'approved openssl'
    ssl.mkdir()
    return windows, ssl


def test_clean_path_does_not_preserve_foreign_tools(tmp_path, monkeypatch):
    windows, ssl = inputs(tmp_path)
    python = tmp_path / 'Python'
    python.mkdir()
    monkeypatch.setenv('PATH', 'foreign/codex/poppler;foreign/conda')
    path = clean_search_path([python], windows, ssl)
    assert str(python) in path and str(ssl) in path
    assert 'poppler' not in path and 'conda' not in path


def test_pair_is_selected_only_from_explicit_directory(tmp_path):
    windows, ssl = inputs(tmp_path)
    for name in OPENSSL_NAMES:
        (ssl / name).write_bytes(b'approved pair')
    selected = select_native_inputs(windows, ssl, version_reader=lambda _: (3, 5, 0, 0))
    assert selected == [ssl / name for name in OPENSSL_NAMES] + [windows / 'System32/ucrtbase.dll']


def test_mixed_openssl_versions_are_rejected(tmp_path):
    windows, ssl = inputs(tmp_path)
    for name in OPENSSL_NAMES:
        (ssl / name).write_bytes(b'library')
    with pytest.raises(RuntimeError, match='zusammengehoerig'):
        select_native_inputs(windows, ssl, version_reader=lambda p: (3, 5 if p.name == OPENSSL_NAMES[0] else 6, 0, 0))


def test_half_pair_is_rejected_instead_of_searching_path(tmp_path):
    windows, ssl = inputs(tmp_path)
    (ssl / OPENSSL_NAMES[0]).write_bytes(b'library')
    with pytest.raises(RuntimeError, match='Unvollstaendig'):
        select_native_inputs(windows, ssl)


def test_unexpected_collected_library_fails_verification(tmp_path):
    source = tmp_path / 'source'
    target = tmp_path / 'bundle'
    source.mkdir(); target.mkdir()
    approved = source / OPENSSL_NAMES[0]
    approved.write_bytes(b'approved')
    expected = snapshot_native_inputs([approved])
    (target / approved.name).write_bytes(b'foreign DLL from inherited PATH')
    with pytest.raises(RuntimeError, match='unerwartete'):
        verify_native_bundle(target, expected)
    (target / approved.name).write_bytes(b'approved')
    verify_native_bundle(target, expected)


def test_missing_pair_requires_explicit_provisioning(tmp_path):
    windows, ssl = inputs(tmp_path)
    with pytest.raises(RuntimeError, match='DRAGONTOOLS_OPENSSL_DIR'):
        select_native_inputs(windows, ssl)


def test_bundle_path_matches_batch_and_ci_options():
    assert bundle_data_root(['--name', 'DragonToolsSmoke', '--distpath=C:/test dist',
                             '--contents-directory', 'Daten']) == Path('C:/test dist/DragonToolsSmoke/Daten')


@pytest.mark.parametrize('corrupt', [False, True])
def test_builder_checks_actual_output_not_just_selected_arguments(tmp_path, monkeypatch, corrupt):
    import shutil
    import sys
    from types import SimpleNamespace
    import PyInstaller.__main__
    from extras import release_native_environment as environment
    from extras.release_pyinstaller import main

    native = tmp_path / 'cv2.pyd'
    native.write_bytes(b'native OpenCV')
    library = tmp_path / OPENSSL_NAMES[0]
    library.write_bytes(b'approved library')
    monkeypatch.setattr(environment, 'prepare_native_environment', lambda: [library])
    monkeypatch.setitem(sys.modules, 'cv2', SimpleNamespace(__file__=str(native)))
    arguments = ['--name', 'Sample', '--distpath', str(tmp_path / 'dist'),
                 '--contents-directory', 'Daten', '--onedir', 'DragonToolsV9.py']
    def run(received):
        assert str(library) + ';.' in received
        target = bundle_data_root(arguments)
        target.mkdir(parents=True)
        shutil.copyfile(library, target / library.name)
        if corrupt:
            (target / library.name).write_bytes(b'accidentally selected foreign library')
    monkeypatch.setattr(PyInstaller.__main__, 'run', run)
    if corrupt:
        with pytest.raises(RuntimeError, match='unerwartete'):
            main(arguments)
    else:
        main(arguments)


@pytest.mark.parametrize('approved', [False, True])
def test_new_matching_pair_requires_explicit_version_approval(tmp_path, approved):
    windows, ssl = inputs(tmp_path)
    for name in OPENSSL_NAMES:
        (ssl / name).write_bytes(b'newer matching pair')
    options = {'version_reader': lambda _: (3, 6, 5, 0)}
    if approved:
        options['expected_version'] = (3, 6, 5)
        assert len(select_native_inputs(windows, ssl, **options)) == 3
    else:
        with pytest.raises(RuntimeError, match='nicht freigegeben'):
            select_native_inputs(windows, ssl, **options)
