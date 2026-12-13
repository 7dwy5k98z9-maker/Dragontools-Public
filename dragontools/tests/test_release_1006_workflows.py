from contextlib import closing
from datetime import date
from types import SimpleNamespace

import pytest

from dragontools.core.media_library_db import _connect, initialize_database
from dragontools.core.media_library_table_editor import delete_library_row, library_rows
from dragontools.core.online_metadata_service import CompositeMetadataClient
from dragontools.core.online_metadata_types import EpisodeMetadataSuggestion
from dragontools.worker import comfyui_video_contract


def test_library_table_search_and_delete_use_the_exact_confirmed_row(tmp_path):
    db = initialize_database(tmp_path / "library.sqlite")
    with closing(_connect(db)) as conn, conn:
        conn.execute("CREATE TABLE fixture (id INTEGER PRIMARY KEY, title TEXT)")
        conn.executemany("INSERT INTO fixture VALUES (?, ?)", [(1, "Änderung"), (2, "Andere")])
    columns, keys, records = library_rows(db, "fixture", "änderung")
    assert records == [(1, "Änderung")]
    with closing(_connect(db)) as conn, conn:
        conn.execute("UPDATE fixture SET title = 'Neu' WHERE id = 1")
    with pytest.raises(ValueError, match="inzwischen geändert"):
        delete_library_row(db, "fixture", columns, keys, records[0])
    delete_library_row(db, "fixture", columns, keys, (1, "Neu"))
    assert library_rows(db, "fixture")[2] == [(2, "Andere")]


def test_episode_fallback_retries_preferred_provider_with_canonical_title():
    def episode(provider):
        return EpisodeMetadataSuggestion(
            "From", 7, 42, "From", "From", 1, 1, "Reise", first_air_year=2022, provider=provider,
        )

    retry_paths = []

    def refresh(path, *, limit):
        retry_paths.append(path.name)
        return (episode("thetvdb"),)

    preferred = SimpleNamespace(
        config=None, resolve_renamer_episode_candidates=lambda path, limit: (),
        refresh_episode_candidates=refresh,
    )
    alternate = SimpleNamespace(config=None, resolve_renamer_episode_candidates=lambda path, limit: (episode("tmdb"),))
    client = CompositeMetadataClient((preferred, alternate))
    assert [entry.provider for entry in client.resolve_renamer_episode_candidates("From.S01E01.mkv")] == ["tmdb"]
    client.retry_preferred_provider = True
    assert [entry.provider for entry in client.resolve_renamer_episode_candidates("From.S01E01.mkv")] == [
        "thetvdb", "tmdb",
    ]
    assert retry_paths == ["From (2022) - S01E01.mkv"]


def test_episode_fallback_searches_the_localized_title_from_the_rename():
    from dataclasses import replace
    from dragontools.core.movie_renamer_parsing import sanitize_filename_part

    title = "Even Though I'm a Super Timid Noble Girl, I've Been Picked by the Second Prince"
    renamed_title = sanitize_filename_part(title, preserve_trailing_period=True)
    alternate_episode = EpisodeMetadataSuggestion(
        title, 7, 42, title, "とても臆病な令嬢", 1, 1, "Episode title",
        first_air_year=2026, provider="tmdb",
    )
    queries = []

    def refresh(path, *, limit):
        queries.append(path.name)
        if renamed_title in path.name:
            return (replace(alternate_episode, provider="thetvdb"),)
        return ()

    preferred = SimpleNamespace(
        config=None, resolve_renamer_episode_candidates=lambda *args, **kw: (),
        refresh_episode_candidates=refresh,
    )
    alternate = SimpleNamespace(
        config=None, resolve_renamer_episode_candidates=lambda *args, **kw: (alternate_episode,),
    )
    client = CompositeMetadataClient((preferred, alternate))
    client.retry_preferred_provider = True
    result = client.resolve_renamer_episode_candidates("Even.Though.Im.a.Super.Timid.Noble.Girl.S01E01.mkv")
    assert [item.provider for item in result] == ["thetvdb", "tmdb"]
    assert queries == [f"{renamed_title} (2026) - S01E01.mkv"]


def test_renamer_handoff_creates_a_row_in_the_converter(qtbot, tmp_path, monkeypatch):
    from dragontools.gui import main_window_tabs
    from dragontools.gui import convert_widget

    source = tmp_path / "From - S01E01 - Reise.mkv"
    source.touch()
    converter = convert_widget.ConvertWidget("h265")
    qtbot.addWidget(converter)
    window = SimpleNamespace(
        _ensure_converter_widget=lambda key: converter,
        statusBar=lambda: SimpleNamespace(showMessage=lambda *args: None),
    )
    monkeypatch.setattr(main_window_tabs, "find_tab_index", lambda _, key: 0 if key == "h265" else -1)
    main_window_tabs._choose_renamer_converter(window)([str(source)])
    assert converter.file_list.get_paths() == [str(source)]


def test_builtin_comfyui_bridge_defers_legacy_frame_count_to_mux(monkeypatch):
    video = {"index": 2, "codec_type": "video"}
    monkeypatch.setattr(comfyui_video_contract, "_probe", lambda *args: {"streams": [video]})
    monkeypatch.setattr(comfyui_video_contract, "_validate_hdr_video", lambda *args: None)
    monkeypatch.setattr(comfyui_video_contract, "_rate", lambda *args: None)
    checks = []
    monkeypatch.setattr(comfyui_video_contract, "_check_decoded_frame_count",
                        lambda _tools, path, *_args, **_kwargs: checks.append(path))
    options = dict(tools=None, worker=None, log=None, input_path="in.mkv", output_path="out.mkv",
                   source_index=2, fps=25, frames=12, encode_args=[])
    assert comfyui_video_contract.verify_comfyui_video(**options, confirm_frames_during_mux=True).success
    assert checks == []
    assert not comfyui_video_contract.verify_comfyui_video(
        **options, encoded_frames=11, confirm_frames_during_mux=True,
    ).success
    assert comfyui_video_contract.verify_comfyui_video(**options).success
    assert checks == ["out.mkv", "in.mkv"]


def test_log_search_filters_by_date_name_and_operation(tmp_path):
    pytest.importorskip("PyQt6")
    from dragontools.gui.log_search_dialog import LogSearchWorker

    path = tmp_path / "Complet Log 12.12.2026_20-12-55.txt"
    path.write_text(
        "Datei-Einstellungen – The Ring Thing.mkv | Original überschreiben: Nein\n"
        "▶ Quelle: The Ring Thing.mkv\n"
        "Auto-Crop: crop=1280:680:0:20 (Quelle: 1280x720)\n"
        "SDR→HDR Enhancement aktiv: BT.709 → BT.2020/PQ.\n"
        "HDR10+ Profil A erzeugt und im Remux geprüft.\n"
        "✅  Konvertiert: The Ring Thing_H265.mkv\n"
        "✅  Original ersetzt: Eine wie keiner.mkv\n",
        encoding="utf-8",
    )
    for kind in ("Original überschreiben deaktiviert", "Konvertiert", "SDR → HDR", "HDR10+ erstellt"):
        worker = LogSearchWorker(tmp_path, "THE RING THING", kind, date(2026, 12, 12), date(2026, 12, 12), None)
        worker.run()
        assert len(worker.rows) == 1
        assert worker.rows[0][0] == "2026-12-12"
