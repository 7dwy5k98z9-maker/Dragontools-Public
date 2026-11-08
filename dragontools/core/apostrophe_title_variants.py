"""Shared apostrophe spelling rules for metadata discovery and comparison."""
from __future__ import annotations

import re
import unicodedata

from .german_title_variants import german_umlaut_search_variants

_APOSTROPHES = str.maketrans({mark: "'" for mark in "’‘ʼ`´＇"})
_INNER_APOSTROPHE = re.compile(r"(?<=\w)'(?=\w)")
# Only additional search terms are restored; display titles are never rewritten.
_CONTRACTIONS = {
    word.replace("'", "").casefold(): word
    for word in (
        "I'm", "I've", "I'll", "I'd", "you're", "you've", "you'll", "you'd",
        "we're", "we've", "we'll", "we'd", "they're", "they've", "they'll", "they'd",
        "don't", "doesn't", "didn't", "isn't", "aren't", "wasn't", "weren't",
        "hasn't", "haven't", "hadn't", "can't", "couldn't", "wouldn't", "shouldn't",
        "won't", "mustn't", "let's", "that's", "what's", "who's", "it's",
    )
}


def _canonical_apostrophes(value: str) -> str:
    # Translate first: NFKC otherwise expands the acute accent into two chars.
    return unicodedata.normalize("NFKC", str(value or "").translate(_APOSTROPHES))


def fold_title_apostrophes(value: str) -> str:
    """Ignore intraword apostrophes without merging separate words."""
    return _INNER_APOSTROPHE.sub("", _canonical_apostrophes(value))


def apostrophe_search_variants(value: str) -> tuple[str, ...]:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ()
    canonical = _canonical_apostrophes(text)
    compact = fold_title_apostrophes(canonical)

    def restore(match: re.Match[str]) -> str:
        word = match.group(0)
        replacement = _CONTRACTIONS.get(word.casefold(), word)
        if word.isupper():
            return replacement.upper()
        if word[:1].isupper():
            return replacement[:1].upper() + replacement[1:]
        return replacement

    restored = re.sub(r"\b\w+\b", restore, compact)
    variants = []
    seen = set()
    for candidate in (text, canonical, compact, restored):
        if candidate.casefold() not in seen:
            seen.add(candidate.casefold())
            variants.append(candidate)
    return tuple(variants)


def title_search_variants(value: str) -> tuple[str, ...]:
    """Keep existing umlaut fallbacks and add apostrophe spelling variants."""
    variants = []
    seen = set()
    for base in german_umlaut_search_variants(value):
        for candidate in apostrophe_search_variants(base):
            if candidate.casefold() not in seen:
                seen.add(candidate.casefold())
                variants.append(candidate)
    return tuple(variants)
