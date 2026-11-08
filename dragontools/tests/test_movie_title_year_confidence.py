from dragontools.core.movie_renamer_candidate_scoring import _candidate_score


def test_matching_year_cannot_turn_different_title_into_perfect_match():
    score = _candidate_score("Resident Evil", 2026, "Resident Dead", 2026)
    assert score < 0.9
    assert score == _candidate_score("Resident Evil", None, "Resident Dead", None)
    assert _candidate_score("Resident Evil", 2026, "Resident Evil", 2026) == 1.0


def test_different_year_still_reduces_confidence():
    assert _candidate_score("Resident Evil", 2026, "Resident Evil", 2002) < 1.0
