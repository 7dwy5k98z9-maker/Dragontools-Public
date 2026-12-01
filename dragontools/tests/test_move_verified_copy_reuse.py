"""Copy receipts remove repeated reads without authorizing stale cleanup."""
import builtins
from pathlib import Path
import json
import os

import pytest

from dragontools.core.move_copy_verification import verify_staged_file_copy
from dragontools.core.move_file_service import MoveFileService
from dragontools.core.move_journal import MoveJournal
from dragontools.core.move_journal_recovery import recover_interrupted_backups
from dragontools.core.transaction_identity import path_receipt


def _copy_service(monkeypatch, journal=None, *, conflict_mode='skip', abort_immediately=lambda: False):
    from dragontools.core import move_transfer_executor as transfer

    def cross_volume(*args, **kwargs):
        raise OSError('cross-volume')

    monkeypatch.setattr(transfer.os, 'link', cross_volume)
    return MoveFileService(conflict_mode=conflict_mode, log=lambda *args: None,
        wait=lambda: None, abort_immediately=abort_immediately, journal=journal)


def _paths(tmp_path):
    source = tmp_path / 'source.mkv'
    source.write_bytes(b'original' * 300_000)
    target = tmp_path / 'target'
    target.mkdir()
    return source, target, target / source.name


def test_full_copy_comparison_produces_existing_journal_receipt_format(tmp_path):
    source, target, destination = _paths(tmp_path)
    destination.write_bytes(source.read_bytes())
    proof = verify_staged_file_copy(source, destination)
    assert proof.source_receipt == path_receipt(source)
    assert proof.staged_receipt == path_receipt(destination)


def test_cross_volume_move_reads_source_once_and_never_rereads_destination(tmp_path, monkeypatch):
    from dragontools.core import transaction_identity as identity

    source, target, destination = _paths(tmp_path)
    destination.write_bytes(b'old version')
    service = _copy_service(monkeypatch, conflict_mode='overwrite')
    reads = []
    original_open = builtins.open

    def tracked(path, mode='r', *args, **kwargs):
        if mode == 'rb' and Path(path).suffix == '.mkv':
            reads.append(Path(path))
        return original_open(path, mode, *args, **kwargs)

    def reject_checksum(*args, **kwargs):
        pytest.fail('A size-verified move must not calculate a content digest')

    monkeypatch.setattr(builtins, 'open', tracked)
    monkeypatch.setattr(identity, '_content_digest', reject_checksum)
    ok, result = service.move(source, target)
    assert ok and result['ok']
    assert destination.read_bytes() == b'original' * 300_000
    assert not source.exists()
    assert reads == [source]


@pytest.mark.parametrize('changed_path', ['source', 'stage'])
def test_changed_size_after_journal_write_never_authorizes_source_deletion(
        tmp_path, monkeypatch, changed_path):
    source, target, destination = _paths(tmp_path)
    original_contents = source.read_bytes()

    class MutatingJournal:
        data = {'files': {str(source): {}}}

        def set_destination(self, *args, **kwargs):
            pass

        def set_commit_proof(self, *args, **kwargs):
            stage = next(target.glob('.__dragontools_partial__*'), None)
            if stage is None:
                return
            changed = source if changed_path == 'source' else stage
            previous = changed.stat()
            changed.write_bytes(b'truncated')
            os.utime(changed, ns=(previous.st_atime_ns, previous.st_mtime_ns))

    service = _copy_service(monkeypatch, journal=MutatingJournal())
    ok, result = service.move(source, target)
    assert not ok and not result['ok']
    assert source.exists()
    assert source.read_bytes() == (b'truncated' if changed_path == 'source' else original_contents)
    assert not destination.exists()
    assert not list(target.iterdir())


def test_copy_changed_since_preparation_is_rejected_even_when_copy_matches(tmp_path, monkeypatch):
    from dragontools.core import move_transfer_executor as transfer

    source, target, destination = _paths(tmp_path)
    service = _copy_service(monkeypatch)
    original_verify = transfer.MoveTransferExecutor._verify_copied_file

    def change_both_before_verification(self, src, staged, *receipts):
        Path(src).write_bytes(b'changed!' * 300_000)
        Path(staged).write_bytes(b'changed!' * 300_000)
        return original_verify(self, src, staged, *receipts)

    monkeypatch.setattr(transfer.MoveTransferExecutor, '_verify_copied_file', change_both_before_verification)
    ok, result = service.move(source, target)
    assert not ok and not result['ok']
    assert source.read_bytes() == b'changed!' * 300_000
    assert not destination.exists()


def test_cancel_during_copy_removes_staging_and_restores_replaced_file(tmp_path, monkeypatch):
    source, target, destination = _paths(tmp_path)
    incoming = b'video' * (2 * 1024 * 1024)
    source.write_bytes(incoming)
    destination.write_bytes(b'old video')
    transferred = []
    service = _copy_service(monkeypatch, conflict_mode='overwrite',
                            abort_immediately=lambda: bool(transferred))

    ok, result = service.move(source, target, hook=transferred.append)

    assert not ok and not result['ok']
    assert 0 < sum(transferred) < len(incoming)
    assert source.read_bytes() == incoming
    assert destination.read_bytes() == b'old video'
    assert list(target.iterdir()) == [destination]


def test_size_mismatch_removes_staging_and_restores_backup(tmp_path, monkeypatch):
    from dragontools.core import move_transfer_executor as transfer

    source, target, destination = _paths(tmp_path)
    original = source.read_bytes()
    destination.write_bytes(b'old version')
    service = _copy_service(monkeypatch, conflict_mode='overwrite')
    original_copystat = transfer.shutil.copystat

    def truncate_copy(src, dst, *args, **kwargs):
        original_copystat(src, dst, *args, **kwargs)
        Path(dst).write_bytes(b'short copy')

    monkeypatch.setattr(transfer.shutil, 'copystat', truncate_copy)
    ok, result = service.move(source, target)

    assert not ok and not result['ok']
    assert source.read_bytes() == original
    assert destination.read_bytes() == b'old version'
    assert list(target.iterdir()) == [destination]


def test_cross_volume_journal_proof_survives_publication_rename(tmp_path, monkeypatch):
    from dragontools.core.move_transfer_executor import MoveTransferExecutor

    class SimulatedCrash(BaseException):
        pass

    source, target, destination = _paths(tmp_path)
    journal = MoveJournal.start(files=[str(source)], root=tmp_path)
    journal.start_file(str(source), target_dir=str(target), dest_path=str(destination))

    def crash_after_source_removal(self, src, dst, *args, **kwargs):
        assert dst == destination and dst.exists()
        src.unlink()
        raise SimulatedCrash

    monkeypatch.setattr(MoveTransferExecutor, 'finish_installed_file', crash_after_source_removal)
    with pytest.raises(SimulatedCrash):
        _copy_service(monkeypatch, journal=journal).move(source, target)

    durable = json.loads(journal.path.read_text(encoding='utf-8'))
    recovery = recover_interrupted_backups(durable)
    assert recovery['completed'] == 1
    assert destination.read_bytes() == b'original' * 300_000
