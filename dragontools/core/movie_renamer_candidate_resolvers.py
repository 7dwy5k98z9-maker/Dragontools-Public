# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .apostrophe_title_variants import title_search_variants
from .movie_renamer_episode_refresh import refresh_if_episode_title_fallback
from .movie_renamer_models import MovieSearchResolver, ParsedSeriesReleaseName, SeriesSearchResolver
from .online_metadata_types import OnlineMetadataError
from .renamer_lookup_scope import current_renamer_lookup


def _resolve_raw_results(
    title: str,
    year: int | None,
    *,
    resolver: MovieSearchResolver | None,
    client: Any | None,
) -> Iterable[Any]:
    queries = title_search_variants(title) or (title,)
    results: list[Any] = []

    def collect(items: Iterable[Any]) -> None:
        for item in items or ():
            if item not in results:
                results.append(item)

    if resolver is not None:
        for query in queries:
            collect(resolver(query, year))
        return results
    if client is None or not hasattr(client, "search_movies"):
        return ()

    config = getattr(client, "config", None)
    fallback_language = getattr(config, "fallback_language", "")
    language = getattr(config, "language", "")
    for query in queries:
        try:
            found = client.search_movies(query, year=year)
            collect(found)
            if not found and fallback_language and fallback_language != language:
                collect(client.search_movies(query, year=year, language=fallback_language))
        except OnlineMetadataError:
            lookup = current_renamer_lookup()
            if results and lookup is not None and lookup.limited:
                break
            raise
    return results


def _resolve_series_results(
    parsed: ParsedSeriesReleaseName,
    *,
    resolver: SeriesSearchResolver | None,
    client: Any | None,
) -> Iterable[Any]:
    queries = title_search_variants(parsed.series) or (parsed.series,)
    if resolver is not None:
        for query in queries:
            results = list(resolver(query, parsed.season, parsed.episode, parsed.year) or [])
            if results:
                return results
        return ()
    if client is None:
        return ()

    resolver_name = (
        "resolve_renamer_episode_candidates"
        if hasattr(client, "resolve_renamer_episode_candidates")
        else "resolve_episode_candidates"
    )
    if hasattr(client, resolver_name):
        resolve_candidates = getattr(client, resolver_name)
        for query in queries:
            lookup = _series_lookup_path(parsed, query)
            suggestions = resolve_candidates(lookup, limit=6)
            if suggestions:
                return refresh_if_episode_title_fallback(client, lookup, suggestions, parsed.episode)

    if hasattr(client, "resolve_episode_file"):
        for query in queries:
            suggestion = client.resolve_episode_file(_series_lookup_path(parsed, query))
            if suggestion is not None:
                return (suggestion,)

    if hasattr(client, "resolve_series"):
        for query in queries:
            series = client.resolve_series(query, year=parsed.year)
            if series is not None:
                return (series,)
    return ()


def _series_lookup_path(parsed: ParsedSeriesReleaseName, query: str) -> Path:
    lookup_name = str(query or parsed.series)
    if parsed.year:
        lookup_name += f" ({parsed.year})"
    lookup_name += f" - S{parsed.season:02d}E{parsed.episode:02d}{parsed.suffix or '.mkv'}"
    return Path(lookup_name)
