from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from urllib.request import Request

import pytest

from dragontools.core import online_metadata_http, renamer_lookup_scope
from dragontools.core.online_metadata import OnlineMetadataConfig, OnlineMetadataError, TheTvdbClient, TmdbClient
from dragontools.core.online_metadata_retry import RetryableOnlineMetadataError, retry_online_metadata_call
from dragontools.core.online_metadata_service import CompositeMetadataClient
from dragontools.core.renamer_lookup_scope import RenamerLookup, RenamerLookupTimeLimit
from dragontools.core.renamer_candidate_decision import apply_candidate_decision


def _lookup(executor, cooldowns=None):
    return RenamerLookup(executor, cooldowns if cooldowns is not None else {}, lambda: False,
                         lambda _delay: False)


def test_renamer_queries_both_providers_in_parallel_and_keeps_order(tmp_path):
    both_started = Barrier(2, timeout=3)
    config = OnlineMetadataConfig(tmdb_read_token="example-token", tvdb_bearer_token="example-token")

    def tmdb_get(_url, _headers, timeout):
        assert timeout == 5.0
        both_started.wait()
        return {"results": [{"id": 7, "title": "Film"}]}

    def tvdb_get(_url, _headers, timeout):
        assert timeout == 5.0
        both_started.wait()
        return {"data": [{"tvdb_id": "8", "name": "Film"}]}

    client = CompositeMetadataClient((
        TheTvdbClient(config, cache_dir=tmp_path / "tvdb", http_get=tvdb_get),
        TmdbClient(config, cache_dir=tmp_path / "tmdb", http_get=tmdb_get),
    ))
    with ThreadPoolExecutor(max_workers=2) as executor, _lookup(executor).activate():
        results = client.search_movies("Film")
    assert [(item["provider"], item["provider_id"]) for item in results] == [
        ("thetvdb", 8), ("tmdb", 7),
    ]


def test_from_episode_recovers_tvdb_on_first_automatic_search():
    first_scope = None

    class Provider:
        config = OnlineMetadataConfig()

        def __init__(self, label, provider, provider_id):
            self.provider_label = label
            self.provider = provider
            self.provider_id = provider_id

        def resolve_renamer_episode_candidates(self, path, *, limit):
            assert Path(path).stem == "From - S01E01"
            if self.provider == "thetvdb" and renamer_lookup_scope.current_renamer_lookup() is first_scope:
                raise RenamerLookupTimeLimit("TheTVDB-Details fehlen nach dem ersten Versuch")
            return ({"series": "From", "season": 1, "episode": 1, "episode_title": "Long Day's Journey Into Night",
                     "provider": self.provider, "provider_id": self.provider_id, "episode_id": self.provider_id},)

    client = CompositeMetadataClient((Provider("TMDB", "tmdb", 7), Provider("TheTVDB", "thetvdb", 8)))
    with ThreadPoolExecutor(max_workers=2) as executor:
        first_scope = _lookup(executor)
        with first_scope.activate():
            results = client.resolve_renamer_episode_candidates("From - S01E01.mkv")
    assert {result["provider"] for result in results} == {"tmdb", "thetvdb"}
    assert not first_scope.unavailable_providers


def test_identical_forced_requests_share_one_response_per_proposal(tmp_path):
    timeouts = []

    def get(_url, _headers, timeout):
        timeouts.append(timeout)
        return {"results": [{"id": 7, "title": "Film"}]}

    client = TmdbClient(OnlineMetadataConfig(tmdb_read_token="example-token"),
                        cache_dir=tmp_path, http_get=get)
    with ThreadPoolExecutor(max_workers=2) as executor:
        with _lookup(executor).activate():
            first = client._request_json("/search/movie", {"query": "Film"}, force_refresh=True)
            first["results"].clear()
            second = client._request_json("/search/movie", {"query": "Film"}, force_refresh=True)
            assert second["results"][0]["id"] == 7
        with _lookup(executor).activate():
            client._request_json("/search/movie", {"query": "Film"}, force_refresh=True)

    assert timeouts == [5.0, 5.0]


def test_rate_limit_defers_only_affected_provider_and_survives_next_proposal(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(renamer_lookup_scope, "monotonic", lambda: clock[0])
    cooldowns = {}
    calls = []

    def rate_limited():
        calls.append("rate-limit")
        raise RetryableOnlineMetadataError("HTTP 429", http_status=429, retry_after=30)

    with ThreadPoolExecutor(max_workers=2) as executor:
        with _lookup(executor, cooldowns).activate():
            with pytest.raises(OnlineMetadataError, match="HTTP 429"):
                retry_online_metadata_call(rate_limited, provider="TheTVDB-Login")
            assert retry_online_metadata_call(lambda: {}, provider="TMDB") == {}
        clock[0] += 15
        with _lookup(executor, cooldowns).activate():
            with pytest.raises(OnlineMetadataError, match="pausiert"):
                retry_online_metadata_call(rate_limited, provider="TheTVDB")
        clock[0] += 15
        with _lookup(executor, cooldowns).activate():
            assert retry_online_metadata_call(lambda: {}, provider="TheTVDB") == {}

    assert calls == ["rate-limit"]


def test_remaining_budget_caps_request_and_rejects_late_result(monkeypatch, tmp_path):
    clock = [100.0]
    monkeypatch.setattr(renamer_lookup_scope, "monotonic", lambda: clock[0])

    def get(_url, _headers, timeout):
        assert timeout == 0.5
        clock[0] += 1
        return {"results": [{"id": 7, "title": "Film"}]}

    client = TmdbClient(OnlineMetadataConfig(tmdb_read_token="example-token"),
                        cache_dir=tmp_path, http_get=get)
    with ThreadPoolExecutor(max_workers=2) as executor:
        lookup = _lookup(executor)
        clock[0] += 11.5
        with lookup.activate(), pytest.raises(RenamerLookupTimeLimit):
            client.search_movies("Film")
    assert lookup.limited
    assert not list(tmp_path.iterdir())


def test_streaming_response_stops_when_its_budget_expires(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(renamer_lookup_scope, "monotonic", lambda: clock[0])
    chunks = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            chunks.append("closed")

        def read1(self, _size):
            chunks.append("read")
            clock[0] += 12
            return b'{"results":'

    monkeypatch.setattr(online_metadata_http, "urlopen", lambda *_args, **_kwargs: Response())
    with ThreadPoolExecutor(max_workers=2) as executor, _lookup(executor).activate():
        with pytest.raises(RenamerLookupTimeLimit):
            online_metadata_http.request_json(Request("https://example.invalid"), 3, label="TMDB")
    assert chunks == ["read", "closed"]


def test_renamer_presents_partial_result_for_review_and_continues(monkeypatch, tmp_path, qtbot):
    from dragontools.gui import movie_renamer_resolver

    def limited_proposal(path, **_options):
        from dragontools.core.movie_renamer import build_movie_rename_proposal

        title = Path(path).stem
        if title == "First":
            lookup = renamer_lookup_scope.current_renamer_lookup()
            try:
                lookup._raise_time_limit()
            except RenamerLookupTimeLimit:
                pass
        return build_movie_rename_proposal(
            path, resolver=lambda *_args: [{"id": 7, "title": title}],
        )

    monkeypatch.setattr(movie_renamer_resolver, "build_rename_proposal", limited_proposal)
    monkeypatch.setattr(movie_renamer_resolver, "client_from_config", lambda *_args: object())
    paths = [tmp_path / "First.mkv", tmp_path / "Second.mkv"]
    worker = movie_renamer_resolver.MovieRenameResolveThread(
        [(index, str(path)) for index, path in enumerate(paths)], None,
    )
    proposals = []
    worker.proposal_ready.connect(lambda _path, _version, result: proposals.append(result))
    with qtbot.waitSignal(worker.finished):
        worker.start()

    first, second = proposals
    assert first.status == "search_partial"
    assert not apply_candidate_decision(first, 0, paths[0]).proposal.can_auto_accept
    assert second.status == "ok"


@pytest.mark.parametrize("tvdb_available", [True, False])
def test_arknights_auto_and_manual_search_give_tvdb_same_opportunity(monkeypatch, tmp_path, qtbot, tvdb_available):
    from dragontools.gui import movie_renamer_resolver

    class Provider:
        def __init__(self, provider, name, provider_id):
            self.config = OnlineMetadataConfig()
            self.provider = provider
            self.provider_label = name
            self.provider_id = provider_id

        def resolve_renamer_episode_candidates(self, path, *, limit):
            assert Path(path).stem == "Arknights - S03E01"
            if self.provider == "thetvdb" and (
                not tvdb_available or renamer_lookup_scope.renamer_request_timeout(10) < 4
            ):
                raise OnlineMetadataError("TheTVDB timed out")
            return ({"series": "Arknights", "season": 3, "episode": 1,
                     "episode_title": "Titel", "provider": self.provider,
                     "provider_id": self.provider_id, "episode_id": 33},)

    client = CompositeMetadataClient((Provider("tmdb", "TMDB", 1), Provider("thetvdb", "TheTVDB", 2)))
    monkeypatch.setattr(movie_renamer_resolver, "client_from_config", lambda *_args: client)
    name = "Arknights.S03E01.Ger.Eng.Sub.EAC3.1080p.WEB.h264-snk.mkv"
    auto_job = (0, str(tmp_path / "auto" / name), "series", "Arknights", False, None, None, 1)
    manual_job = (1, str(tmp_path / "manual" / name), "series", "Arknights", False, None, None, 2)
    worker = movie_renamer_resolver.MovieRenameResolveThread([auto_job], None)
    worker.enqueue_priority([manual_job])
    proposals = {}
    worker.proposal_ready.connect(lambda _path, version, result: proposals.update({version: result}))
    with qtbot.waitSignal(worker.finished):
        worker.start()

    expected_providers = {"tmdb", "thetvdb"} if tvdb_available else {"tmdb"}
    assert set(proposals) == {1, 2}
    for proposal in proposals.values():
        assert {candidate.provider for candidate in proposal.candidates} == expected_providers
        if not tvdb_available:
            assert proposal.status == "search_partial"
            assert any("TheTVDB" in warning for warning in proposal.warnings)
