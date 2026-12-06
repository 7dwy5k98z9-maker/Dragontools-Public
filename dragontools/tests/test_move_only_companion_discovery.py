from pathlib import Path

import pytest

from dragontools.core import move_companion_discovery, sidecar_journal
from dragontools.core.movie_renamer import rename_movie_file
from dragontools.core.move_companion_discovery import (
    RenameCompanionIndex,
    discover_move_companions,
    merge_discovered_move_companions,
)


def test_rename_batch_reuses_folder_scan_and_consumes_shared_sidecar(tmp_path, monkeypatch):
    monkeypatch.setattr(sidecar_journal, "app_documents_dir", lambda _root=None: tmp_path / "journal")
    scan = move_companion_discovery._scan_companions
    scanned = []

    def count_scan(folder):
        scanned.append(folder)
        return scan(folder)

    monkeypatch.setattr(move_companion_discovery, "_scan_companions", count_scan)
    specific, general = tmp_path / "Film.de.mkv", tmp_path / "Film.mkv"
    shared = tmp_path / "Film.de.srt"
    general_nfo = tmp_path / "Film.nfo"
    for path in (specific, general, shared, general_nfo):
        path.write_text(path.name, encoding="utf-8")
    index = RenameCompanionIndex()

    rename_movie_file(specific, "Erste.mkv", companion_index=index)
    rename_movie_file(general, "Zweite.mkv", companion_index=index)

    assert scanned == [tmp_path]
    assert (tmp_path / "Erste.srt").read_text(encoding="utf-8") == shared.name
    assert (tmp_path / "Zweite.nfo").read_text(encoding="utf-8") == general_nfo.name
    assert not shared.exists()


def test_rename_batch_rejects_replaced_companion_after_directory_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(sidecar_journal, "app_documents_dir", lambda _root=None: tmp_path / "journal")
    first, second = tmp_path / "First.mkv", tmp_path / "Second.mkv"
    first.touch()
    second.touch()
    subtitle = tmp_path / "Second.de.srt"
    subtitle.write_bytes(b"old")
    index = RenameCompanionIndex()
    rename_movie_file(first, "First done.mkv", companion_index=index)
    subtitle.write_bytes(b"new subtitle")

    with pytest.raises(OSError, match="Begleitdatei wurde seit der Erfassung verändert"):
        rename_movie_file(second, "Second done.mkv", companion_index=index)

    assert second.exists()
    assert subtitle.read_bytes() == b"new subtitle"
    assert not (tmp_path / "Second done.mkv").exists()


def test_move_only_discovers_matching_sidecars_nfo_and_trickplay(tmp_path: Path) -> None:
    video = tmp_path / "Episode 01.mkv"
    video.write_bytes(b"video")
    expected = [
        tmp_path / "Episode 01.de.srt",
        tmp_path / "Episode 01.de.forced.sup",
        tmp_path / "Episode 01.ass",
        tmp_path / "Episode 01.nfo",
        tmp_path / "Episode 01.chapters.xml",
        tmp_path / "Episode 01_chapters.xml",
        tmp_path / "Episode 01.metadata.json",
        tmp_path / "Episode 01-poster.jpg",
        tmp_path / "Episode 01.txt",
        tmp_path / "Episode 01.trickplay",
    ]
    for path in expected[:-1]:
        path.write_text("x", encoding="utf-8")
    expected[-1].mkdir()
    (expected[-1] / "00001.jpg").write_bytes(b"jpg")

    # Must not steal companions belonging to neighbouring media or generic files.
    (tmp_path / "Episode 010.de.srt").write_text("wrong", encoding="utf-8")
    (tmp_path / "Episode 010.chapters.xml").write_text("wrong", encoding="utf-8")
    (tmp_path / "movie.nfo").write_text("generic", encoding="utf-8")
    (tmp_path / "Episode 01.mp4").write_bytes(b"another video")
    (tmp_path / "Old title.trickplay").mkdir()

    found = {Path(value).name for value in discover_move_companions(video)}
    assert found == {path.name for path in expected}


def test_move_only_merges_with_existing_artifact_sidecars_without_duplicates(tmp_path: Path) -> None:
    video = tmp_path / "Film.mkv"
    subtitle = tmp_path / "Film.de.srt"
    generated = tmp_path / "Film.generated.srt"
    video.write_bytes(b"video")
    subtitle.write_text("sub", encoding="utf-8")
    generated.write_text("generated", encoding="utf-8")

    merged = merge_discovered_move_companions(
        [str(video)],
        {str(video): [str(generated), str(subtitle)]},
    )
    assert merged[str(video)] == [str(generated), str(subtitle)]


def test_move_only_matches_any_named_type_but_respects_other_video_owners(tmp_path):
    video = tmp_path / "Film.mkv"
    video.touch()
    expected = ["Film.xml", "Film.json", "Film", "Film_chapters.xml", "Film-poster.jpg", "Film.eng.forced.ass"]
    for name in expected:
        (tmp_path / name).write_bytes(b"companion")
    for name in ["Film.de.mkv", "Film_extra.mp4", "Film 2.mkv"]:
        (tmp_path / name).write_bytes(b"other video")
    for name in ["Film.de.xml", "Film.de.forced.ass", "Film_extra.json", "Film 2.xml", "Different.xml"]:
        (tmp_path / name).write_bytes(b"belongs elsewhere")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "Film.xml").write_bytes(b"different folder")
    assert {Path(p).name for p in discover_move_companions(video)} == set(expected)
