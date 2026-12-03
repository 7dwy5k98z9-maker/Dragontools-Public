from __future__ import annotations

from pathlib import Path

import pytest

from dragontools.core.move_transaction import (
    PathSwapTransaction,
    PathTransactionRollbackError,
)


def _tree_pair(tmp_path: Path):
    source = tmp_path / "source" / "Season"
    destination = tmp_path / "target" / "Season"
    source.mkdir(parents=True)
    destination.mkdir(parents=True)
    (source / "new.txt").write_text("new", encoding="utf-8")
    (destination / "old.txt").write_text("old", encoding="utf-8")
    backup = destination.with_name(destination.name + ".backup")
    return source, destination, backup


def test_stage_copy_failure_keeps_existing_destination_and_cleans_partial(tmp_path, monkeypatch):
    import dragontools.core.move_transaction as module

    source, destination, backup = _tree_pair(tmp_path)
    tx = PathSwapTransaction(source, destination, backup)

    def failing_copytree(_src, dst, *args, **kwargs):
        partial = Path(dst)
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "partial.txt").write_text("partial", encoding="utf-8")
        raise OSError("simulierter Copy-Fehler")

    monkeypatch.setattr(module.shutil, "copytree", failing_copytree)

    with pytest.raises(OSError, match="simulierter Copy-Fehler"):
        tx.stage()

    assert source.exists()
    assert (destination / "old.txt").read_text(encoding="utf-8") == "old"
    assert not backup.exists()
    assert tx.staging_path is None or not tx.staging_path.exists()


def test_commit_failure_restores_old_destination(tmp_path, monkeypatch):
    import dragontools.core.move_transaction as module

    source, destination, backup = _tree_pair(tmp_path)
    tx = PathSwapTransaction(source, destination, backup)
    stage = tx.stage()
    real_replace = module.os.rename

    def failing_replace(src, dst):
        if Path(src) == stage and Path(dst) == destination:
            raise OSError("simulierter Commit-Fehler")
        return real_replace(src, dst)

    monkeypatch.setattr(module.os, "rename", failing_replace)

    with pytest.raises(OSError, match="simulierter Commit-Fehler"):
        tx.commit()

    assert source.exists()
    assert destination.exists()
    assert (destination / "old.txt").read_text(encoding="utf-8") == "old"
    assert not backup.exists()


def test_backup_callback_failure_is_rolled_back_and_propagated(tmp_path):
    source, destination, backup = _tree_pair(tmp_path)
    tx = PathSwapTransaction(source, destination, backup)
    tx.stage()

    class JournalFailure(RuntimeError):
        pass

    def fail_journal(_original, _backup):
        raise JournalFailure("Journal nicht schreibbar")

    with pytest.raises(JournalFailure, match="Journal nicht schreibbar"):
        tx.commit(on_backup=fail_journal)

    assert destination.exists()
    assert (destination / "old.txt").read_text(encoding="utf-8") == "old"
    assert not backup.exists()
    assert source.exists()


def test_backup_receipt_failure_rolls_original_back_before_finishing_journal(tmp_path, monkeypatch):
    from dragontools.core.output_replace import commit_staged_output
    from dragontools.core.replace_journal import list_replace_journals

    original = tmp_path / "original.mkv"
    staging = tmp_path / "encoded.mkv"
    original.write_bytes(b"old media")
    staging.write_bytes(b"new media")
    receipt = PathSwapTransaction._receipt

    def fail_backup_receipt(self, path, **kwargs):
        if path == self.backup_path:
            raise PermissionError("temporärer Lesefehler beim Backup")
        return receipt(self, path, **kwargs)

    monkeypatch.setattr(PathSwapTransaction, "_receipt", fail_backup_receipt)
    with pytest.raises(PermissionError, match="temporärer Lesefehler"):
        commit_staged_output(source=original, staging=staging, destination=original,
                             journal_root=tmp_path, log=lambda *_: None)

    assert original.read_bytes() == b"old media"
    assert staging.read_bytes() == b"new media"
    assert not list_replace_journals(tmp_path)


def test_changed_content_at_install_rolls_destination_back(tmp_path, monkeypatch):
    import dragontools.core.move_transaction as module

    source, destination, backup = _tree_pair(tmp_path)
    transaction = PathSwapTransaction(source, destination, backup)
    stage = transaction.stage()
    publish = module.publish_staged_no_replace

    def change_before_install(src, dst):
        if src == stage:
            (stage / "new.txt").write_text("changed", encoding="utf-8")
        publish(src, dst)

    monkeypatch.setattr(module, "publish_staged_no_replace", change_before_install)
    with pytest.raises(OSError, match="Kopie wurde während der Ziel-Übergabe verändert"):
        transaction.commit()

    assert (destination / "old.txt").read_text(encoding="utf-8") == "old"
    assert (source / "new.txt").read_text(encoding="utf-8") == "new"
    assert not backup.exists()


def test_changed_backup_before_validation_stays_available_for_recovery(tmp_path, monkeypatch):
    import dragontools.core.move_transaction as module

    source, destination, backup = _tree_pair(tmp_path)
    transaction = PathSwapTransaction(source, destination, backup)
    transaction.stage()
    publish = module.publish_staged_no_replace

    def change_backup_after_rename(src, dst):
        publish(src, dst)
        if dst == backup:
            (backup / "old.txt").write_text("changed", encoding="utf-8")

    monkeypatch.setattr(module, "publish_staged_no_replace", change_backup_after_rename)
    with pytest.raises(PathTransactionRollbackError):
        transaction.commit()

    assert not destination.exists()
    assert (backup / "old.txt").read_text(encoding="utf-8") == "changed"
    assert (source / "new.txt").read_text(encoding="utf-8") == "new"


def test_successful_commit_keeps_backup_until_explicit_discard(tmp_path):
    source, destination, backup = _tree_pair(tmp_path)
    tx = PathSwapTransaction(source, destination, backup)
    tx.stage()
    tx.commit()

    assert tx.committed is True
    assert source.exists(), "Quell-Cleanup ist bewusst Sache des aufrufenden Workflows"
    assert (destination / "new.txt").read_text(encoding="utf-8") == "new"
    assert (backup / "old.txt").read_text(encoding="utf-8") == "old"

    tx.discard_backup()
    assert not backup.exists()


@pytest.mark.parametrize("same_path", [True, False])
def test_replace_reuses_content_reads_within_one_commit(tmp_path, same_path):
    from dragontools.core.conversion_job_report import ConversionJobReport
    from dragontools.core import transaction_identity
    from dragontools.core.output_replace import commit_staged_output

    original = tmp_path / "movie.mkv"
    staging = tmp_path / "encoded.mkv"
    destination = original if same_path else original.with_suffix(".mp4")
    original.write_bytes(b"old media")
    staging.write_bytes(b"new media content")
    reader = transaction_identity._receipt_reader(original, original.lstat())
    if reader is None:
        pytest.skip("File system has no supported digest reuse")
    with reader:
        if transaction_identity._digest_key(reader, transaction_identity.stat_identity(original)) is None:
            pytest.skip("File system has no change timestamp")

    report = ConversionJobReport()
    with report.activate():
        result = commit_staged_output(
            source=original, staging=staging, destination=destination,
            journal_root=tmp_path, log=lambda *_: None,
        )
    assert not result.cleanup_pending
    assert destination.read_bytes() == b"new media content"
    assert not staging.exists()
    assert 2 <= report.content_reads <= (4 if same_path else 3)
    if same_path:
        assert report.content_bytes <= 2 * (len(b"old media") + len(b"new media content"))
    else:
        assert not original.exists()
        assert report.content_bytes <= len(b"old media") + 2 * len(b"new media content")


@pytest.mark.parametrize("same_path, changed_name", [
    (True, "original"), (True, "staging"), (False, "original"), (False, "staging"),
])
def test_replace_detects_same_size_change_with_restored_mtime(tmp_path, monkeypatch, same_path, changed_name):
    import os

    from dragontools.core import output_replace
    from dragontools.core.replace_journal import ReplaceJournal

    original = tmp_path / "original.mkv"
    staging = tmp_path / "encoded.mkv"
    destination = original if same_path else original.with_suffix(".mp4")
    original.write_bytes(b"ORIGINAL")
    staging.write_bytes(b"ENCODED!")
    changed = {"original": original, "staging": staging}[changed_name]
    start = ReplaceJournal.start

    def change_after_journal(**kwargs):
        journal = start(**kwargs)
        stamp = changed.stat()
        changed.write_bytes(b"CHANGED!")
        os.utime(changed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        return journal

    monkeypatch.setattr(ReplaceJournal, "start", change_after_journal)
    options = dict(source=original, staging=staging, destination=destination,
                   journal_root=tmp_path, log=lambda *_: None)
    if not same_path and changed == original:
        result = output_replace.commit_staged_output(**options)
        assert result.cleanup_pending and destination.read_bytes() == b"ENCODED!"
    else:
        with pytest.raises(OSError):
            output_replace.commit_staged_output(**options)
        assert staging.read_bytes() == (b"CHANGED!" if changed == staging else b"ENCODED!")
    assert original.read_bytes() == (b"CHANGED!" if changed == original else b"ORIGINAL")


def test_receipt_reuse_requires_a_fresh_read_without_a_stable_reader(tmp_path, monkeypatch):
    from dragontools.core import transaction_identity
    from dragontools.core.conversion_job_report import ConversionJobReport

    path = tmp_path / "movie.mkv"
    path.write_bytes(b"old media")
    monkeypatch.setattr(transaction_identity, "_receipt_reader", lambda *_: None)
    report = ConversionJobReport()
    with report.activate(), transaction_identity.reuse_content_digests():
        first = transaction_identity.path_receipt(path)
        second = transaction_identity.path_receipt(path)
    assert first == second
    assert report.content_reads == 2
    assert report.content_bytes == 2 * len(b"old media")


def test_ntfs_receipt_rehashes_when_the_file_is_open_for_writing(tmp_path):
    from dragontools.core import transaction_identity
    from dragontools.core.conversion_job_report import ConversionJobReport

    path = tmp_path / "movie.mkv"
    path.write_bytes(b"old media")
    reader = transaction_identity._receipt_reader(path, path.lstat())
    if reader is None:
        pytest.skip("File system has no NTFS receipt reader")
    reader.close()

    report = ConversionJobReport()
    with report.activate(), transaction_identity.reuse_content_digests():
        original = transaction_identity.path_receipt(path)
        with path.open("r+b"):
            assert transaction_identity.path_receipt(path) == original
    assert report.content_reads == 2


def test_failed_rollback_surfaces_backup_path(tmp_path, monkeypatch):
    import dragontools.core.move_transaction as module

    source, destination, backup = _tree_pair(tmp_path)
    tx = PathSwapTransaction(source, destination, backup)
    stage = tx.stage()
    real_replace = module.os.rename

    def fail_commit_and_rollback(src, dst):
        src_p, dst_p = Path(src), Path(dst)
        if src_p == stage and dst_p == destination:
            raise OSError("commit kaputt")
        if src_p == backup and dst_p == destination:
            raise OSError("rollback kaputt")
        return real_replace(src, dst)

    monkeypatch.setattr(module.os, "rename", fail_commit_and_rollback)

    with pytest.raises(PathTransactionRollbackError) as exc_info:
        tx.commit()

    exc = exc_info.value
    assert exc.backup_path == backup
    assert backup.exists(), "Altbestand muss bei Rollbackfehler unter Backupnamen erhalten bleiben"
    assert not destination.exists()
    assert source.exists()


def test_external_staging_can_survive_commit_failure_for_caller_recovery(tmp_path, monkeypatch):
    import dragontools.core.move_transaction as module

    destination = tmp_path / "film.mkv"
    staging = tmp_path / "encoded.tmp.mkv"
    backup = tmp_path / "film.mkv.backup"
    destination.write_bytes(b"original")
    staging.write_bytes(b"encoded")

    tx = PathSwapTransaction(
        source=staging,
        destination=destination,
        backup_path=backup,
        staging_path=staging,
        preserve_staging_on_rollback=True,
    )
    real_replace = module.os.rename

    def failing_replace(src, dst):
        if Path(src) == staging and Path(dst) == destination:
            raise OSError("simulierter Commit-Fehler")
        return real_replace(src, dst)

    monkeypatch.setattr(module.os, "rename", failing_replace)

    with pytest.raises(OSError, match="simulierter Commit-Fehler"):
        tx.commit()

    assert destination.read_bytes() == b"original"
    assert staging.read_bytes() == b"encoded"
    assert not backup.exists()
