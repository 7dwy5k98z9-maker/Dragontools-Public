from dragontools.core.movie_renamer_candidate_resolvers import _resolve_raw_results
from dragontools.core.movie_renamer_candidate_scoring import _candidate_score


def test_umlaut_variant_adds_tmdb_even_when_tvdb_already_matched():
    tvdb = {"title": "Frozen", "provider": "thetvdb", "id": 1}
    tmdb = {"title": "Die Eiskönigin - völlig unverfroren", "provider": "tmdb", "id": 1}
    queries = []

    def resolver(query, year):
        queries.append(query)
        return [tvdb, tmdb] if "Eiskönigin" in query else [tvdb]

    results = list(_resolve_raw_results("Die Eiskoenigin - voellig unverfroren", 2013,
        resolver=resolver, client=None))
    assert results == [tvdb, tmdb]
    assert "Die Eiskönigin - völlig unverfroren" in queries
    assert _candidate_score("Die Eiskoenigin - voellig unverfroren", 2013,
        tmdb["title"], 2013) == 1.0
