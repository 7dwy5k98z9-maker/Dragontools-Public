# -*- coding: utf-8 -*-
from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .online_metadata_tvdb_helpers import _tvdb_record_id
from .online_metadata_common import (
    EpisodeMetadataSuggestion,
    OnlineMetadataError,
    OnlineMetadataNotFoundError,
    OnlineMetadataResponseError,
    _float_or_none,
    _int_or_none,
    compare_metadata_text,
    normalize_episode_metadata_title,
    parse_series_query,
)
from .renamer_lookup_scope import RenamerLookupTimeLimit, current_renamer_lookup
from .online_metadata_tvdb_candidate_cache import collect_candidate_records
from .online_metadata_tvdb_helpers import (
    _tvdb_localized_title,
    _tvdb_text,
    _year_from_tvdb_record,
)


def _candidate_request(path: str | Path):
    try:
        from ..rules.move_rules import parse_series_match_details
        from ..rules.renamer_rules import (
            candidate_discovery_floor,
            retry_without_year_enabled,
            series_search_queries,
        )
    except Exception:
        return None

    parsed = parse_series_match_details(Path(path).name)
    if not parsed or not parsed.get("series"):
        return None
    series_query = parse_series_query(Path(path).name)
    query = (series_query.title or str(parsed["series"])).strip()
    season = int(parsed.get("season") or 0)
    episode = int(parsed.get("episode") or 0)
    if not query or season < 0 or episode <= 0:
        return None
    return {
        "query": query,
        "year": series_query.year,
        "season": season,
        "episode": episode,
        "search_terms": series_search_queries(query),
        "retry_without_year": retry_without_year_enabled(),
        "title_floor": candidate_discovery_floor(),
    }


def _collect_records(client, request: dict[str, Any]) -> list[dict[str, Any]]:
    return collect_candidate_records(client, request)


def _record_rank(client, record: dict[str, Any], *, query: str, year: int | None) -> tuple[float, int, float]:
    names = (
        _tvdb_localized_title(record, client.config.language),
        _tvdb_localized_title(record, client.config.fallback_language),
        _tvdb_text(record, "name_translated", "name"),
        _tvdb_text(record, "originalName", "original_name", "originalTitle", "original_title"),
    )
    query_key = compare_metadata_text(query)
    title_score = max(
        (SequenceMatcher(None, query_key, compare_metadata_text(name)).ratio()
         for name in names if str(name or "").strip()),
        default=0.0,
    )
    candidate_year = _year_from_tvdb_record(record)
    year_score = int(year is not None and candidate_year is not None and int(year) == int(candidate_year))
    return title_score, year_score, float(record.get("score") or 0.0)


def _build_suggestion(
    client,
    *,
    path,
    request,
    record,
    series_builder,
    force_refresh: bool = False,
) -> EpisodeMetadataSuggestion | None:
    series_id = _tvdb_record_id(record)
    if series_id is None:
        return None
    series = series_builder(
        request["query"], request["year"], record, force_refresh=force_refresh
    )
    if series is None:
        return None
    try:
        selected = client.resolve_episode_record(
            series_id, request["season"], request["episode"], force_refresh=force_refresh
        )
    except OnlineMetadataNotFoundError:
        selected = None
    if selected is None:
        return None
    episode_id = _int_or_none(
        selected.get("id")
        or selected.get("tvdb_id")
        or selected.get("tvdbId")
        or selected.get("episode_id")
    )
    if episode_id is None:
        raise OnlineMetadataResponseError(
            "TheTVDB-Episodendatensatz enthält keine gültige ID."
        )
    title, title_is_fallback = normalize_episode_metadata_title(
        _tvdb_text(selected, "name_translated", "name", "title"),
        request["episode"],
        source_path=path,
    )
    return EpisodeMetadataSuggestion(
        query_series=request["query"],
        series_tmdb_id=series_id,
        episode_tmdb_id=episode_id,
        show_name=series.name,
        original_show_name=series.original_name,
        season_number=request["season"],
        episode_number=request["episode"],
        title=title,
        first_air_year=series.first_air_year,
        overview=_tvdb_text(selected, "overview", "overview_translated"),
        air_date=str(selected.get("aired") or selected.get("firstAired") or selected.get("air_date") or "").strip(),
        runtime_min=_int_or_none(selected.get("runtime") or selected.get("runtime_min")),
        vote_average=_float_or_none(selected.get("score")),
        provider="thetvdb",
        series_provider_id=series_id,
        episode_provider_id=episode_id,
        title_is_fallback=title_is_fallback,
    )


def resolve_episode_candidates(
    client,
    path: str | Path,
    *,
    limit: int = 6,
    series_builder,
    force_refresh: bool = False,
) -> tuple[EpisodeMetadataSuggestion, ...]:
    request = _candidate_request(path)
    if request is None:
        return ()
    records = _collect_records(client, request)
    if not records:
        return ()

    ranked = sorted(
        [(_record_rank(client, record, query=request["query"], year=request["year"]), record) for record in records],
        key=lambda pair: pair[0], reverse=True,
    )
    suggestions: list[EpisodeMetadataSuggestion] = []
    errors: list[OnlineMetadataError] = []
    cap = max(1, int(limit))
    for rank, record in ranked:
        if rank[0] < request["title_floor"]:
            break
        try:
            suggestion = _build_suggestion(
                client, path=path, request=request, record=record,
                series_builder=series_builder, force_refresh=force_refresh,
            )
        except OnlineMetadataError as exc:
            errors.append(exc)
            if isinstance(exc, RenamerLookupTimeLimit):
                break
            continue
        if suggestion is not None:
            suggestions.append(suggestion)
        if len(suggestions) >= cap:
            break
    if errors and not suggestions:
        raise errors[-1]
    if errors and (lookup := current_renamer_lookup()) is not None:
        lookup.unavailable_providers.add("TheTVDB")
    return tuple(suggestions)


__all__ = ["resolve_episode_candidates"]
