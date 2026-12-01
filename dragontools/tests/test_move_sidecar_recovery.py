from __future__ import annotations


def _service(tmp_path, *, move_file=None):
    from dragontools.core.move_sidecars import MoveSidecarService

    reports = []
    return MoveSidecarService(
        filme_path="",
        trickplay_conflict_mode="skip",
        nfo_movie_target_name="movie.nfo",
        move_file=move_file or (lambda *_args, **_kwargs: (False, {})),
        log=lambda *_args: None,
        append_report=lambda result, *_args: reports.append(result),
        set_last_result=lambda _result: None,
    ), reports


def test_missing_source_sidecar_is_success_when_expected_target_exists(tmp_path):
    source = tmp_path / "work" / "episode.de.srt"
    target = tmp_path / "TV" / "Serie"
    target.mkdir(parents=True)
    (target / source.name).write_text("already moved", encoding="utf-8")
    service, reports = _service(tmp_path)
    from dragontools.core.transaction_identity import path_receipt
    service._companion_proofs[service._path_key(source)] = {
        'destination': str(target / source.name), 'receipt': path_receipt(target / source.name)}

    result = service.move_sidecars("episode.mkv", str(target), [str(source)])

    assert result["ok"] is True
    assert result["already_present"] == 1
    assert result["failed"] == 0
    assert reports[0]["already_present"] is True


def test_missing_source_sidecar_remains_retryable_when_target_is_missing(tmp_path):
    source = tmp_path / "work" / "episode.de.srt"
    target = tmp_path / "TV" / "Serie"
    target.mkdir(parents=True)
    service, _reports = _service(tmp_path)

    result = service.move_sidecars("episode.mkv", str(target), [str(source)])

    assert result["ok"] is False
    assert result["failed"] == 1


def test_staged_trickplay_uses_only_top_level_metadata(tmp_path, monkeypatch):
    from pathlib import Path

    source = tmp_path / 'episode.trickplay'
    source.mkdir()
    (source / '0001.jpg').write_bytes(b'image')
    target = tmp_path / 'target'
    target.mkdir()
    service, _ = _service(tmp_path)
    original_iterdir = Path.iterdir

    def reject_verification_walk(path):
        if path.suffix == '.trickplay' or path.name.startswith('.__dragontools_partial__'):
            raise AssertionError(f'Unexpected verification walk of {path}')
        return original_iterdir(path)

    monkeypatch.setattr(Path, 'iterdir', reject_verification_walk)

    staged = service.stage_before_video('episode.mkv', str(target), [str(source)])
    receipt = staged['results'][0]['receipt']
    assert receipt['verification'] == 'metadata'
    assert receipt['identity'][2] is None
    done = service.move_sidecars('episode.mkv', str(target), [str(source)],
                                 staged_paths=staged['staged_paths'])

    assert done['ok'] and not source.exists()
    assert (target / source.name / '0001.jpg').read_bytes() == b'image'


def test_existing_subtitle_uses_sidecar_transfer_without_byte_check(tmp_path, monkeypatch):
    from dragontools.core import move_transfer_executor as transfer
    from dragontools.core.move_file_service import MoveFileService

    source = tmp_path / 'episode.de.srt'
    source.write_bytes(b'new subtitle')
    target = tmp_path / 'target'
    target.mkdir()
    destination = target / source.name
    destination.write_bytes(b'old subtitle')
    files = MoveFileService(conflict_mode='overwrite', log=lambda *_: None,
                            wait=lambda: None, abort_immediately=lambda: False)
    service, _ = _service(tmp_path, move_file=files.move)

    def force_copy(*args):
        raise OSError('cross-volume transfer')

    def reject_byte_check(*args):
        raise AssertionError('Unexpected byte check for a subtitle')

    monkeypatch.setattr(transfer.os, 'link', force_copy)
    monkeypatch.setattr(transfer, 'verify_move_copy_size', reject_byte_check)

    result = service.move_sidecars('episode.mkv', str(target), [str(source)])

    assert result['ok'] and not source.exists()
    assert destination.read_bytes() == b'new subtitle'
    assert list(target.iterdir()) == [destination]
