"""Language selection for each individual source video."""
from ..core.lang_codes import lang_iso_tag


def select_extraction_streams(streams, languages=()):
    wanted = {lang_iso_tag(code) for code in languages}
    if not wanted:
        return list(streams), False
    matches = [s for s in streams if lang_iso_tag((s.get("tags") or {}).get("language", "und")) in wanted]
    return (matches, False) if matches else (list(streams), bool(streams))
