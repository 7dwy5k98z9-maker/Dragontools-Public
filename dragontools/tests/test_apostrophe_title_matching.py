"""Apostrophe spelling differences must survive discovery and title ranking."""
from urllib.parse import parse_qs, urlparse

import pytest

from dragontools.core.movie_renamer import build_series_rename_proposal
from dragontools.core.movie_renamer_candidate_scoring import _series_title_similarity
from dragontools.core.online_metadata import OnlineMetadataConfig, TheTvdbClient, TmdbClient
from dragontools.core.online_metadata_parsing import compare_metadata_text
from dragontools.rules import renamer_rules


@pytest.fixture(autouse=True)
def default_matching_rules(monkeypatch):
    monkeypatch.setattr(renamer_rules, "_RULES_CACHE", renamer_rules.migrate_renamer_rules({}))


@pytest.mark.parametrize("mark", ["'", "’", "‘", "ʼ", "`", "´", "＇", ""])
@pytest.mark.parametrize("left,right", [("I{}m Dating a Dark Summoner", "I'm Dating a Dark Summoner"),
                                       ("Dragon{}s Dogma", "Dragon's Dogma"),
                                       ("L{}Homme", "L'Homme")])
def test_title_comparison_ignores_apostrophe_spelling(mark, left, right):
    left = left.format(mark)
    assert compare_metadata_text(left) == compare_metadata_text(right)
    assert _series_title_similarity(left, right) == 1.0


def test_apostrophe_tolerance_preserves_other_word_boundaries_and_unicode():
    assert compare_metadata_text("I am") != compare_metadata_text("Im")
    assert compare_metadata_text("Spider-Man") != compare_metadata_text("Spiderman")
    assert compare_metadata_text("劇場版モノノ怪") == "劇場版モノノ怪"


@pytest.mark.parametrize("source", ["Im", "I'm", "I’m", "I`m"])
def test_search_includes_full_apostrophe_variants_before_fuzzy_prefixes(source):
    title = source + " Dating a Dark Summoner"
    terms = renamer_rules.series_search_queries(title, include_fuzzy=False)
    assert terms[0] == title
    assert "I'm Dating a Dark Summoner" in terms
    assert "Im Dating a Dark Summoner" in terms
    assert len(terms) == len({term.casefold() for term in terms})


@pytest.mark.parametrize("provider", ["thetvdb", "tmdb"])
@pytest.mark.parametrize("spelling", ["Im", "I’m", "I`m"])
@pytest.mark.parametrize("scenario", ["apostrophe_only", "provider_localization"])
def test_renamer_discovers_apostrophe_title_despite_unrelated_search_hits(tmp_path, provider, spelling, scenario):
    title = "I'm Dating a Dark Summoner"
    queries = []

    def get(url, *_args):
        path = urlparse(url).path
        params = parse_qs(urlparse(url).query)
        if path.endswith(("/search", "/search/tv")):
            query = params["query"][0]
            queries.append(query)
            # Reproduce provider behavior: TVDB only discovers the title when
            # the contraction is omitted; TMDB's German hit has a Japanese name.
            matched = query == title
            if scenario == "provider_localization":
                matched = query == "Dating a Dark Summoner" if provider == "thetvdb" else query in (title, "Im Dating a Dark Summoner")
            name = title if matched else "Moonlocked: I'm Dating a Werewolf"
            series_id = 123 if matched else 456
            if provider == "thetvdb":
                return {"data": [{"id": f"series-{series_id}", "name": name, "year": "2026",
                                  "translations": {"eng": name}}]}
            if matched and scenario == "provider_localization" and params["language"] == ["de-DE"]:
                name = "ダークサモナーとデキている"
            return {"results": [{"id": series_id, "name": name, "original_name": "ダークサモナーとデキている" if matched else name,
                                  "first_air_date": "2026-01-01"}]}
        if path.endswith("/series/123/extended"):
            return {"data": {"id": 123, "name": title, "firstAired": "2026-01-01"}}
        if path.endswith("/series/456/extended"):
            return {"data": {"id": 456, "name": "Moonlocked: I'm Dating a Werewolf", "firstAired": "2026-01-01"}}
        if "/series/123/episodes/" in path:
            return {"data": {"episodes": [{"id": 1003, "seasonNumber": 1, "number": 3,
                                             "name": "Die Begegnung", "aired": "2026-01-15"}]}}
        if path.endswith("/tv/123/season/1"):
            return {"id": 321, "season_number": 1, "episodes": [
                {"id": 1003, "season_number": 1, "episode_number": 3,
                 "name": "Die Begegnung", "air_date": "2026-01-15"}]}
        if path.endswith("/tv/456/season/1"):
            return {"id": 654, "season_number": 1, "episodes": [
                {"id": 2003, "season_number": 1, "episode_number": 3,
                 "name": "Unpassende Episode", "air_date": "2026-01-15"}]}
        if path.endswith("/tv/123"):
            return {"id": 123, "name": title, "first_air_date": "2026-01-01"}
        raise AssertionError(url)

    config = OnlineMetadataConfig(
        series_provider=provider, tvdb_enabled=True, tvdb_bearer_token="test-token",
        tmdb_enabled=True, tmdb_read_token="test-token", cache_enabled=False,
        language="de-DE", fallback_language="en-US",
    )
    client_type = TheTvdbClient if provider == "thetvdb" else TmdbClient
    client = client_type(config, cache_dir=tmp_path, http_get=get)
    proposal = build_series_rename_proposal(
        tmp_path / f"{spelling}.Dating.a.Dark.Summoner.S01E03.The.Dark.Summoner.and.the.Phantom.Smen.Thief.1080p.AMZN.WEB-DL.DDP2.0.H.264-VARYG.mkv", client=client,
    )
    assert title in queries
    assert proposal.selected is not None, proposal.warnings
    assert proposal.selected.provider == provider
    assert proposal.selected.provider_id == 123
    assert proposal.selected.year == 2026
    assert proposal.selected.episode_title == "Die Begegnung"
    assert proposal.confidence == 1.0
    # Search variants use the existing batch cache on subsequent episodes/files.
    request_count = len(queries)
    again = client.resolve_renamer_episode_candidates(
        f"{spelling}.Dating.a.Dark.Summoner.S01E03.mkv"
    )
    assert again and again[0].series_provider_id == 123
    assert len(queries) == request_count
