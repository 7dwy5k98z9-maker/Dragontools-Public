# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from pathlib import Path

from .movie_renamer_models import ParsedMovieReleaseName, ParsedSeriesReleaseName
from .online_metadata_common import default_episode_title, normalize_episode_metadata_title, parse_series_query
from .path_syntax import path_compare_key
from .move_companion_discovery import RenameCompanionIndex, discover_move_companions
from .move_transaction import publish_staged_no_replace
from .sidecar_journal import SidecarJournal
from .sidecar_transaction import SidecarCommitTransaction
from .renamer_file_commit import rename_prepared_file
from .online_metadata_parsing import _extract_metadata_year
from ..rules.renamer_rules import sanitize_renamer_text, strip_configured_release_groups

VIDEO_SUFFIXES = {
    ".mkv",
    ".mp4",
    ".avi",
    ".m4v",
    ".mov",
    ".ts",
    ".m2ts",
    ".mts",
    ".webm",
    ".wmv",
    ".flv",
    ".mpg",
    ".mpeg",
}


TECHNICAL_TAG_PATTERNS: tuple[tuple[str, str], ...] = (
    # DragonTools patch: series release normalization v1
    ("German", r"\b(?:German|Deutsch|Ger|Deu|DED|Dubbed)\b"),
    ("Dual Language", r"\b(?:DL|Dual(?:[ -]?Language)?|MULTI)\b"),
    ("Subbed", r"\b(?:Subbed|Subs?|Forced|SED|Synced)\b"),
    ("Auflösung", r"\b(?:4320p|2160p|1440p|1080p|720p|576p|480p|18p|UHD|HD)\b"),
    ("Quelle", r"\b(?:BluRay|BDRip|BRRip|WEB[- ]?DL|WEBRip|WEB|HDTV|DVDRip|DVD|Remux|AmazonHD|AZHD|AMZN)\b"),
    ("Video", r"\b(?:HEVC|H265|H\.265|AVC|H264|H\.264|x265|x264|AV1|MPEG2|MPEG4)\b"),
    ("HDR", r"\b(?:DV|DoVi|Dolby[ -]?Vision|HDR10\+?|HDR10Plus|HDR|HLG)\b"),
    ("Audio", r"\b(?:DTSHD|DTS[- ]?HD|DTS|TrueHD|Atmos|EAC3|E-AC3|AC3|DDP|DD(?:20|51|71)?|AAC|FLAC|MP3)\b"),
    ("Release", r"\b(?:PROPER|REPACK|REAL|INTERNAL|COMPLETE|GERMAN|MULTi|UNCUT)\b"),
    ("Anime", r"\b(?:ANiME|Anime)\b"),
)


EDITION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("Director's Cut", r"\bDirectors?\s+Cut\b|\bDirector['’]s\s+Cut\b"),
    ("Extended Cut", r"\bExtended\s+Cut\b|\bExtended\b"),
    ("Unrated", r"\bUnrated\b"),
    ("Theatrical Cut", r"\bTheatrical\s+Cut\b|\bTheatrical\b"),
    ("Remastered", r"\bRemastered\b|\bRestored\b"),
    ("Ultimate Cut", r"\bUltimate\s+Cut\b"),
    ("Final Cut", r"\bFinal\s+Cut\b"),
    ("Uncut", r"\bUncut\b"),
)

_YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
_RELEASE_GROUP_RE = re.compile(r"-(?P<group>[A-Za-z0-9][A-Za-z0-9._]{1,32})$")
_SERIES_EPISODE_RE = re.compile(
    r"(?<!\w)(?:"
    r"S\s*\d{1,4}[.\-_\s]*E\s*\d{1,4}(?:[-_ ]?E?\d{1,4})*"
    r"|E\s*\d{1,4}[.\-_\s]*S\s*\d{1,4}"
    r"|EP(?:ISODE)?[.\-_\s]*\d{1,4}"
    r"|E\s*\d{1,4}"
    r"|\d{1,4}\s*x\s*\d{1,4}"
    r")(?!\d)",
    re.IGNORECASE,
)
_EPISODE_ONLY_RE = re.compile(
    r"(?<!\w)EP(?:ISODE)?[.\-_\s]*(?P<episode>\d{1,4})(?!\d)",
    re.IGNORECASE,
)
_BARE_EPISODE_ONLY_RE = re.compile(
    r"(?<!\w)E\s*(?P<episode>\d{1,4})(?!\d)(?![.\-_\s]*S\s*\d)",
    re.IGNORECASE,
)

def _looks_like_series_release_group(stem: str, episode_marker: re.Match[str], group_match: re.Match[str]) -> bool:
    """Konservative Release-Gruppen-Erkennung fuer Serien.

    Ein einzelnes normales Wort am Ende eines Episodentitels (z. B.
    ``-Abschlussevent``) darf nicht als Scene-Gruppe gelten. Echte Gruppen
    werden weiterhin erkannt, wenn vor ihnen technische Release-Tags stehen
    oder der Gruppenname selbst klar release-typisch aussieht.
    """
    if group_match.start() < episode_marker.end():
        return False

    group = group_match.group("group").strip(".-_ ")
    if len(group) < 2:
        return False

    between = stem[episode_marker.end(): group_match.start()]
    normalized_between = _normalize_release_text(between)
    if _find_named_patterns(normalized_between, TECHNICAL_TAG_PATTERNS):
        return True

    letters = [ch for ch in group if ch.isalpha()]
    uppers = sum(ch.isupper() for ch in letters)
    lowers = sum(ch.islower() for ch in letters)

    # Klassische Scene-/P2P-Gruppen: GRP, NIMA4K, DETAiLS, SiXTYNiNE usw.
    if letters and lowers == 0 and uppers >= 2:
        return True
    if any(ch.isdigit() for ch in group) and uppers >= 1:
        return True
    if uppers >= 2 and lowers >= 1:
        return True
    if any(ch in "._" for ch in group) and uppers >= 1:
        return True

    return False

def parse_movie_release_name(value: str | Path) -> ParsedMovieReleaseName:
    source = Path(str(value))
    name = source.name
    suffix = source.suffix if source.suffix.lower() in VIDEO_SUFFIXES else ""
    stem = source.stem if suffix else str(value)

    stem, configured_groups = strip_configured_release_groups(stem)
    is_probable_series = bool(_SERIES_EPISODE_RE.search(stem))
    release_groups = list(configured_groups)

    group_match = _RELEASE_GROUP_RE.search(stem)
    if group_match and _movie_release_group(stem, group_match):
        detected = group_match.group("group").strip(".-_ ")
        if detected and detected.casefold() not in {item.casefold() for item in release_groups}:
            release_groups.append(detected)
        stem = stem[: group_match.start()].strip(".-_ ")

    release_group = ", ".join(release_groups)
    normalized = _normalize_release_text(stem, preserve_title_hyphens=True)
    edition_hints = _find_named_patterns(normalized, EDITION_PATTERNS)
    technical_tags = _find_named_patterns(normalized, TECHNICAL_TAG_PATTERNS)

    year: int | None = None
    _detected_year, year_match = _extract_metadata_year(normalized)
    title_text = normalized
    if year_match:
        year = int(year_match.group(1))
        title_text = normalized[: year_match.start()]
    else:
        title_text = _strip_named_patterns(title_text, EDITION_PATTERNS)
        title_text = _strip_named_patterns(title_text, TECHNICAL_TAG_PATTERNS)

    query_title = _cleanup_title(title_text, preserve_title_hyphens=True)
    warnings: list[str] = []
    if not query_title:
        query_title = _cleanup_title(normalized, preserve_title_hyphens=True) or source.stem
        warnings.append("Suchname konnte nur grob aus dem Dateinamen abgeleitet werden.")
    if year is None:
        warnings.append("Kein Jahr im Dateinamen erkannt.")
    if edition_hints:
        warnings.append("Edition-Hinweis erkannt, wird nicht automatisch in den Zielnamen geschrieben.")
    if release_group:
        warnings.append(f"Release-Gruppe erkannt/gefiltert: {release_group}")
    if is_probable_series:
        warnings.append("Serienmuster erkannt.")

    return ParsedMovieReleaseName(
        source_name=name,
        suffix=suffix or source.suffix,
        query_title=query_title,
        year=year,
        is_probable_series=is_probable_series,
        release_group=release_group,
        edition_hints=edition_hints,
        technical_tags=technical_tags,
        warnings=tuple(warnings),
    )


def parse_series_release_name(value: str | Path) -> ParsedSeriesReleaseName | None:
    # DragonTools patch: series release normalization v2
    source = Path(str(value))
    suffix = source.suffix if source.suffix.lower() in VIDEO_SUFFIXES else source.suffix
    original_stem = source.stem if suffix else str(value)
    stem, configured_groups = strip_configured_release_groups(original_stem)
    release_groups = list(configured_groups)

    # Heuristische Suffix-Gruppe weiterhin erkennen. Konfigurierte Gruppen
    # werden vorher explizit an Anfang/Ende entfernt und können deshalb auch
    # Prefix-Schemata wie STARS.Show.S01E01 sauber abdecken.
    episode_marker = _SERIES_EPISODE_RE.search(stem)
    group_match = _RELEASE_GROUP_RE.search(stem)
    if (
        group_match
        and episode_marker
        and _looks_like_series_release_group(stem, episode_marker, group_match)
    ):
        detected = group_match.group("group").strip(".-_ ")
        if detected and detected.casefold() not in {item.casefold() for item in release_groups}:
            release_groups.append(detected)
        stem = stem[: group_match.start()].strip(".-_ ")

    release_group = ", ".join(release_groups)
    clean_name = f"{stem}{suffix}" if suffix else stem

    try:
        from ..rules.move_rules import parse_series_match_details
    except Exception:
        parse_series_match_details = None

    details = parse_series_match_details(clean_name) if parse_series_match_details else None
    episode_only = _EPISODE_ONLY_RE.search(stem)
    bare_episode_only = _BARE_EPISODE_ONLY_RE.search(stem)
    season_missing = False
    season_inferred = False

    series_query = parse_series_query(clean_name)
    parsed_episodes: tuple[int, ...] = ()
    multi_episode_warning = ""
    identity = _series_episode_identity(details, stem, series_query, episode_only, bare_episode_only)
    if identity is None:
        return None
    series, season, episode, parsed_episodes, multi_episode_warning, season_missing, season_inferred = identity

    match = _SERIES_EPISODE_RE.search(stem)
    episode_title = _cleanup_episode_title(stem[match.end():] if match else "")

    year: int | None = series_query.year

    technical_tags = _find_named_patterns(_normalize_release_text(stem), TECHNICAL_TAG_PATTERNS)
    warnings: list[str] = []
    if release_group:
        warnings.append(f"Release-Gruppe erkannt/gefiltert: {release_group}")
    if season_missing:
        warnings.append("Staffel fehlt im EPxx-Muster und muss vor der Metadatensuche gewählt werden.")
    if season_inferred:
        warnings.append(
            f"Nur E{episode:02d} erkannt; Staffel 1 wurde als Standard angenommen und kann im Renamer manuell geändert werden."
        )
    if not episode_title:
        warnings.append("Kein lokaler Episodentitel im Dateinamen erkannt.")
    if parsed_episodes:
        warnings.append(
            "Mehrfachfolge erkannt: " + "".join(f"E{value:02d}" for value in parsed_episodes)
        )
    elif multi_episode_warning:
        warnings.append(multi_episode_warning)

    return ParsedSeriesReleaseName(
        source_name=source.name,
        suffix=suffix,
        series=series,
        season=season,
        episode=episode,
        episode_title=episode_title,
        year=year,
        release_group=release_group,
        technical_tags=technical_tags,
        warnings=tuple(warnings),
        season_missing=season_missing,
        episodes=parsed_episodes,
        episode_mapping_required=bool(multi_episode_warning),
    )


def build_target_filename(title: str, year: int | None, suffix: str) -> str:
    safe_title = sanitize_filename_part(title).strip()
    if year:
        base = f"{safe_title} ({int(year)})"
    else:
        base = safe_title
    clean_suffix = suffix if suffix.startswith(".") else f".{suffix}" if suffix else ""
    return f"{base}{clean_suffix}"


def build_series_target_filename(series: str, season: int, episode: int, episode_title: str, suffix: str) -> str:
    return build_series_multi_target_filename(
        series, season, (episode,), (episode_title,), suffix, title_mode="all"
    )


def build_series_multi_target_filename(
    series: str,
    season: int,
    episodes,
    episode_titles,
    suffix: str,
    *,
    title_mode: str = "all",
) -> str:
    """Build ``S01E01E02...`` names for one-to-four episode mappings.

    The helper is deliberately usable outside the metadata browser so explicit
    mappings and normal candidate application share one filename contract.
    """
    numbers = tuple(int(value) for value in episodes)
    if not numbers:
        raise ValueError("Mindestens eine Episode ist erforderlich.")
    if any(value <= 0 for value in numbers):
        raise ValueError("Episodennummern müssen größer als 0 sein.")
    if len(numbers) > 4:
        raise ValueError("Mehr als vier Episoden pro Datei werden nicht unterstützt.")
    if numbers != tuple(range(numbers[0], numbers[0] + len(numbers))):
        raise ValueError("Mehrfachfolgen müssen aufeinanderfolgende Episoden verwenden.")

    safe_series = sanitize_filename_part(series, fallback="Serie", preserve_trailing_period=True)
    ep_code = f"S{int(season):02d}" + "".join(f"E{value:02d}" for value in numbers)
    raw_titles = list(episode_titles or ())
    normalized: list[str] = []
    for idx, episode in enumerate(numbers):
        raw = raw_titles[idx] if idx < len(raw_titles) else ""
        title, _fallback = normalize_episode_metadata_title(raw, episode)
        normalized.append(sanitize_filename_part(title, fallback=default_episode_title(episode)))

    mode = str(title_mode or "all").strip().lower()
    if mode == "none":
        title = ""
    elif mode == "first":
        title = normalized[0] if normalized else ""
    else:
        title = " + ".join(value for value in normalized if value)

    base = f"{safe_series} - {ep_code}"
    if title:
        base += f" - {title}"
    clean_suffix = suffix if suffix.startswith(".") else f".{suffix}" if suffix else ""
    return f"{base}{clean_suffix}"


def sanitize_filename_part(
    value: str,
    *,
    fallback: str = "Film",
    preserve_trailing_period: bool = False,
) -> str:
    # Zentraler Renamer-Sanitizer: dieselben konfigurierten Zeichenregeln werden
    # auch von Preflight/Online-Metadaten verwendet.
    return sanitize_renamer_text(
        value,
        fallback=fallback,
        preserve_trailing_period=preserve_trailing_period,
    )


def _cleanup_episode_title(value: str) -> str:
    text = str(value or "")
    text = re.sub(r"[\[\]{}()]", " ", text)
    text = text.replace("_", " ")
    text = re.sub(r"^[\s._:;,-]+", " ", text)
    text = re.sub(r"\s*[-–—]\s*", " ", text)
    text = re.sub(r"(?<=[A-Za-zÄÖÜäöüß])\.(?=[A-Za-zÄÖÜäöüß])", " ", text)
    text = re.sub(r"(?<=[A-Za-zÄÖÜäöüß])\.(?=\d)", " ", text)
    text = re.sub(r"(?<=\d)\.(?=[A-Za-zÄÖÜäöüß])", " ", text)
    text = _strip_named_patterns(text, TECHNICAL_TAG_PATTERNS)
    text = _strip_named_patterns(text, EDITION_PATTERNS)
    text = _YEAR_RE.sub(" ", text)
    text = re.sub(r"\b(?:Part|Pt)\s+(\d+)\b", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    return text


def rename_movie_file(
    source_path: str | Path, target_name: str, *, companion_index: RenameCompanionIndex | None = None,
) -> Path:
    """Rename one media file and its stem-bound companions transactionally.

    The Renamer is not a remuxer: changing ``.mkv`` to ``.mp4`` by filename
    alone would create a container/extension lie, so the source container
    suffix is immutable here.  NFO/subtitle/trickplay companions are committed
    before the video and protected by the existing durable sidecar journal.
    """
    source = Path(source_path)
    if not (source.exists() or source.is_symlink()):
        raise FileNotFoundError(f"Quelldatei existiert nicht: {source}")

    requested = Path(str(target_name or "").strip())
    requested_suffix = requested.suffix
    if requested_suffix and requested_suffix.casefold() != source.suffix.casefold():
        raise ValueError(
            "Der Renamer darf den Container nicht durch Umbenennen ändern: "
            f"{source.suffix or '(ohne Endung)'} -> {requested_suffix}. "
            "Bitte dafür Convert/Remux verwenden."
        )
    requested_stem = requested.stem if requested_suffix else requested.name
    target = source.with_name(sanitize_filename_part(requested_stem) + source.suffix)
    if source.name == target.name:
        return source

    source_key = path_compare_key(source)
    target_key = path_compare_key(target)
    if (target.exists() or target.is_symlink()) and target_key != source_key:
        raise FileExistsError(f"Zieldatei existiert bereits: {target}")

    expected = companion_index.for_video(source) if companion_index is not None else None
    companions = list(expected) if expected is not None else [Path(path) for path in discover_move_companions(source)]
    result = rename_prepared_file(
        source, target, companions=companions, expected_companions=expected,
        publish=publish_staged_no_replace, transaction_cls=SidecarCommitTransaction, journal_cls=SidecarJournal,
    )
    if companion_index is not None:
        companion_index.consume(companions)
    return result


def _movie_release_group(stem, match):
    group = match.group('group')
    if _find_named_patterns(_normalize_release_text(stem[:match.start()]), TECHNICAL_TAG_PATTERNS):
        return True
    return group.isupper() and sum(char.isalpha() for char in group) >= 2


def _normalize_release_text(value: str, *, preserve_title_hyphens=False) -> str:
    text = str(value or "")
    text = re.sub(r"[\[\]{}()]", " ", text)
    text = text.replace("_", " ").replace(".", " ")
    separator = r"\s+[-–—]\s*|\s*[-–—]\s+" if preserve_title_hyphens else r"\s*[-–—]\s*"
    text = re.sub(separator, " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _cleanup_title(value: str, *, preserve_title_hyphens=False) -> str:
    text = _normalize_release_text(value, preserve_title_hyphens=preserve_title_hyphens)
    text = re.sub(r"\b(?:Part|Pt)\s+(\d+)\b", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    return text


def _find_named_patterns(value: str, patterns: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    found: list[str] = []
    for label, pattern in patterns:
        if re.search(pattern, value, flags=re.IGNORECASE):
            found.append(label)
    return tuple(dict.fromkeys(found))


def _strip_named_patterns(value: str, patterns: tuple[tuple[str, str], ...]) -> str:
    text = value
    for _label, pattern in patterns:
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip(" .-_")


def _series_episode_identity(details, stem, series_query, episode_only, bare_episode_only):
    parsed_episodes = ()
    multi_episode_warning = ''
    season_missing = season_inferred = False
    if details and details.get("series"):
        series = series_query.title or str(details.get("series") or "").strip()
        season = int(details.get("season") or 0)
        episode = int(details.get("episode") or 0)
        raw_episodes = tuple(int(value) for value in (details.get("episodes") or ()) if int(value) > 0)
        if len(raw_episodes) > 1:
            if len(raw_episodes) <= 4 and raw_episodes == tuple(range(raw_episodes[0], raw_episodes[0] + len(raw_episodes))):
                parsed_episodes = raw_episodes
            else:
                multi_episode_warning = (
                    "Mehrfachfolgen-Muster ist nicht aufeinanderfolgend oder umfasst mehr als vier Episoden; "
                    "bitte Episoden explizit zuordnen oder die Start-Episode manuell bestätigen."
                )
    elif episode_only:
        # EP01/EP1 enthält eine Episode, aber keine Staffel. Der Parser gibt
        # die Folge bereits strukturiert zurück; die GUI fragt die Staffel vor
        # der Provider-Suche explizit ab. Staffel 0 bleibt dadurch weiterhin
        # ausschließlich ein bewusst gewählter Specials-Wert.
        series = series_query.title.strip()
        if not series:
            prefix = stem[: episode_only.start()]
            series = _cleanup_title(prefix)
        if not series:
            return None
        season = 0
        episode = int(episode_only.group("episode"))
        season_missing = True
    elif bare_episode_only:
        # Scene-/P2P-Namen verwenden haeufig nur E19 statt S01E19. Fuer den
        # Renamer ist Staffel 1 der sichere praktische Standard, soll aber
        # jederzeit ueber die manuelle Staffelwahl ueberschreibbar bleiben.
        series = series_query.title.strip()
        if not series:
            prefix = stem[: bare_episode_only.start()]
            series = _cleanup_title(prefix)
        if not series:
            return None
        season = 1
        episode = int(bare_episode_only.group("episode"))
        season_inferred = True
    else:
        return None

    return series, season, episode, parsed_episodes, multi_episode_warning, season_missing, season_inferred
