from pathlib import Path

import pytest

from dragontools.rules import renamer_rules
from dragontools.rules.move_path_helpers import sanitize_win_segment
from dragontools.rules.move_rules import resolve_target_path
from dragontools.rules.move_series_directories import resolve_series_root_dir
from dragontools.core.movie_renamer_parsing import sanitize_filename_part


@pytest.fixture
def character_rules(monkeypatch):
    def configure(rows):
        rules = renamer_rules.migrate_renamer_rules({'character_replacements': rows})
        monkeypatch.setattr(renamer_rules, '_RULES_CACHE', rules)
    configure([{'character': ':', 'replacement': ' -'}])
    return configure


def test_folder_uses_same_configured_replacement_as_renamer(character_rules):
    title = 'The Rat: A Witchers Tale'
    expected = 'The Rat - A Witchers Tale'
    assert sanitize_win_segment(title) == sanitize_filename_part(title) == expected


def test_film_and_collection_targets_share_character_rules(character_rules, tmp_path):
    title = 'The Rat: A Witchers Tale (2025)'
    single = resolve_target_path(kind='film', base_path=str(tmp_path), film_name=title)
    assert Path(single) == tmp_path / 'T' / 'The Rat - A Witchers Tale (2025)'
    collection = resolve_target_path(kind='film', base_path=str(tmp_path), film_name=title,
                                     series_name='The Witcher: Collection', mode='series')
    assert Path(collection) == tmp_path / 'T' / 'The Witcher - Collection' / 'The Rat - A Witchers Tale (2025)'


def test_series_folder_and_season_use_character_rules(character_rules, tmp_path):
    result = resolve_target_path(kind='series', base_path=str(tmp_path),
                                 series_name='The Rat: A Witchers Tale', season=2)
    assert Path(result) == tmp_path / 'The Rat - A Witchers Tale' / 'Staffel 02'
    root = resolve_series_root_dir(str(tmp_path), 'The Rat: A Witchers Tale')
    assert Path(root) == tmp_path / 'The Rat - A Witchers Tale'


def test_explicit_existing_series_directory_is_preserved(character_rules, tmp_path):
    existing = tmp_path / 'The Rat_ A Witchers Tale'
    existing.mkdir()
    result = resolve_target_path(kind='series', base_path=str(tmp_path),
                                 series_name='The Rat: A Witchers Tale', series_dir=str(existing), season=1)
    assert Path(result) == existing / 'Staffel 01'
    assert existing.is_dir()


def test_rule_changes_are_used_without_a_second_folder_ruleset(character_rules):
    character_rules([{'character': ':', 'replacement': ''}])
    assert sanitize_win_segment('The Rat: A Witchers Tale') == 'The Rat A Witchers Tale'
    character_rules([{'character': ':', 'replacement': ' -'}])
    assert sanitize_win_segment('The Rat: A Witchers Tale') == 'The Rat - A Witchers Tale'


def test_windows_protection_still_applies_to_user_replacements(character_rules):
    character_rules([{'character': ':', 'replacement': '/\\?'}])
    assert sanitize_win_segment('Film: Titel') == 'Film___ Titel'
    assert sanitize_win_segment('CON') == 'CON_'
    assert sanitize_win_segment(' ... ', fallback='Unbekannt') == 'Unbekannt'
    assert sanitize_win_segment('Film. ') == 'Film'
