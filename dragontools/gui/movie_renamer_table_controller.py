# -*- coding: utf-8 -*-
"""Table state and proposal presentation for the movie/series renamer."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QPersistentModelIndex, Qt
from PyQt6.QtWidgets import QComboBox, QTableWidgetItem

from ..core.movie_renamer import (
    MovieRenameProposal,
    RenameProposal,
    SeriesRenameProposal,
    build_target_filename,
    parse_movie_release_name,
    parse_series_release_name,
    sanitize_filename_part,
)
from ..core.renamer_candidate_decision import apply_candidate_decision, base_candidate_warnings
from ..core.path_syntax import path_compare_key
from .movie_renamer_candidate_combo import WideCandidateComboBox
from .movie_renamer_table_search import MovieRenamerTableSearchMixin
from .movie_renamer_series_override_state import MovieRenamerSeriesOverrideStateMixin
from .movie_renamer_year_edit import MovieRenamerYearStateMixin


class RenamerColumns:
    ACCEPT = 0
    STATUS = 1
    TYPE = 2
    SOURCE = 3
    QUERY = 4
    SERIES = 5
    YEAR = 6
    MATCH = 7
    PROVIDER = 8
    SCORE = 9
    TARGET = 10
    HINTS = 11


class MovieRenamerTableController(MovieRenamerYearStateMixin, MovieRenamerSeriesOverrideStateMixin, MovieRenamerTableSearchMixin):
    def __init__(self, table) -> None:
        self.table = table
        self.columns = RenamerColumns
        self._path_rows: dict[str, list[QPersistentModelIndex]] = {}
        self.table.model().rowsAboutToBeRemoved.connect(self._forget_removed_rows)
        self.table.model().modelReset.connect(self._path_rows.clear)

    def add_row(self, path: Path) -> int:
        return self.add_rows([path])[0]

    def add_rows(self, paths: list[Path]) -> list[int]:
        if not paths:
            return []
        first = self.table.rowCount()
        updates = self.table.updatesEnabled()
        sorting = self.table.isSortingEnabled()
        added = []
        self.table.setUpdatesEnabled(False)
        if sorting:
            self.table.setSortingEnabled(False)
        try:
            self.table.setRowCount(first + len(paths))
            for row, path in enumerate(paths, first):
                self._populate_row(row, path)
                added.append(self._remember_path(row, path))
        except Exception:
            self.table.setRowCount(first + len(added))
            raise
        finally:
            if sorting:
                self.table.setSortingEnabled(True)
            self.table.setUpdatesEnabled(updates)
        return [index.row() for index in added]

    def _populate_row(self, row: int, path: Path) -> None:
        movie_parsed = parse_movie_release_name(path)
        series_parsed = parse_series_release_name(path) if movie_parsed.is_probable_series else None

        accept = QTableWidgetItem("")
        accept.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        accept.setCheckState(Qt.CheckState.Unchecked)
        accept.setData(Qt.ItemDataRole.UserRole, {
            "path": str(path),
            "proposal": None,
            "season_missing": bool(series_parsed is not None and series_parsed.season_missing),
            "season_override": None,
            "episode_override": None,
        })
        self.table.setItem(row, self.columns.ACCEPT, accept)

        self.set_item(
            row,
            self.columns.STATUS,
            "⚠️ Staffel fehlt" if series_parsed is not None and series_parsed.season_missing else "bereit",
            editable=False,
        )
        self.set_item(row, self.columns.TYPE, "Serie" if series_parsed is not None else "Film", editable=False)
        self.set_item(row, self.columns.SOURCE, path.name, editable=False, tooltip=str(path))
        self.set_item(
            row,
            self.columns.QUERY,
            (
                f"EP{series_parsed.episode:02d}"
                if series_parsed.season_missing
                else f"S{series_parsed.season:02d}E{series_parsed.episode:02d}"
            )
            if series_parsed is not None
            else movie_parsed.query_title,
            editable=False,
        )
        self.set_item(row, self.columns.SERIES, series_parsed.series if series_parsed is not None else "", editable=False)
        self.set_item(row, self.columns.YEAR, str((series_parsed.year if series_parsed else movie_parsed.year) or ""), editable=False)
        self.set_item(row, self.columns.MATCH, "", editable=False)
        self.set_item(row, self.columns.PROVIDER, "", editable=False)
        self.set_item(row, self.columns.SCORE, "", editable=False)
        self.set_item(row, self.columns.TARGET, "", editable=True)
        warnings = series_parsed.warnings if series_parsed is not None else movie_parsed.warnings
        self.set_item(row, self.columns.HINTS, "; ".join(warnings), editable=False)

    def on_proposal_ready(self, row: int, proposal: RenameProposal) -> None:
        if row < 0 or row >= self.table.rowCount():
            return
        self.set_row_accepted(row, False)
        self.set_row_proposal(row, proposal)
        self.set_item(row, self.columns.TYPE, "Serie" if isinstance(proposal, SeriesRenameProposal) else "Film", editable=False)
        self.set_item(row, self.columns.QUERY, self.proposal_query_text(proposal), editable=False)
        self.set_item(row, self.columns.SERIES, self.proposal_series_text(proposal), editable=False)
        self.set_item(row, self.columns.YEAR, str(proposal.parsed.year or ""), editable=False)
        if proposal.candidates:
            self.install_candidate_combo(row, proposal)
            self.apply_candidate(row, self.selected_candidate_index(proposal), update_combo=False)
            return

        self.table.removeCellWidget(row, self.columns.MATCH)
        self.set_item(row, self.columns.MATCH, "kein Treffer", editable=False)
        self.set_item(row, self.columns.PROVIDER, "", editable=False)
        self.set_item(row, self.columns.SCORE, "", editable=False)
        fallback = proposal.target_name or build_target_filename(
            proposal.parsed.query_title,
            proposal.parsed.year,
            proposal.parsed.suffix,
        )
        if proposal.status == 'needs_episode_mapping':
            fallback = ''
        self.set_item(row, self.columns.TARGET, fallback, editable=True)
        self.set_item(row, self.columns.HINTS, "; ".join(proposal.warnings), editable=False)
        self.set_status(row, self.status_label(proposal.status))

    def install_candidate_combo(self, row: int, proposal: RenameProposal) -> None:
        combo = WideCandidateComboBox(self.table)
        for idx, candidate in enumerate(proposal.candidates):
            label = getattr(candidate, "choice_label", getattr(candidate, "display_title", f"Treffer {idx + 1}"))
            combo.addItem(label, idx)
        combo.setCurrentIndex(self.selected_candidate_index(proposal))
        index = QPersistentModelIndex(self.table.model().index(row, self.columns.MATCH))
        combo.currentIndexChanged.connect(lambda _idx: self.on_candidate_combo_changed(combo, index))
        self.table.setCellWidget(row, self.columns.MATCH, combo)

    def on_candidate_combo_changed(self, combo: QComboBox, index: QPersistentModelIndex) -> None:
        if index.isValid() and self.table.cellWidget(index.row(), self.columns.MATCH) is combo:
            idx = combo.currentData()
            self.apply_candidate(index.row(), int(idx if idx is not None else combo.currentIndex()), update_combo=False)

    def apply_candidate(self, row: int, candidate_index: int, *, update_combo: bool = True) -> None:
        proposal = self.row_proposal(row)
        if proposal is None or not proposal.candidates:
            return
        decision = apply_candidate_decision(proposal, candidate_index, Path(self.row_path(row)))
        updated = decision.proposal
        if updated.selected != proposal.selected or updated.target_name != proposal.target_name:
            self.set_row_accepted(row, False)
        if isinstance(updated, SeriesRenameProposal):
            self.set_item(row, self.columns.SERIES, updated.parsed.series, editable=False)
        self.set_row_proposal(row, updated)
        self.set_item(row, self.columns.YEAR, str(decision.year or ""), editable=False)
        self.set_item(row, self.columns.PROVIDER, decision.provider_label, editable=False)
        self.set_item(row, self.columns.SCORE, decision.score_text, editable=False)
        self.set_item(row, self.columns.TARGET, updated.target_name, editable=True)
        self.set_item(row, self.columns.HINTS, "; ".join(updated.warnings), editable=False)
        self.set_status(row, self.status_label(updated.status))
        if update_combo:
            combo = self.table.cellWidget(row, self.columns.MATCH)
            if isinstance(combo, QComboBox):
                combo.setCurrentIndex(decision.index)

    @staticmethod
    def base_candidate_warnings(warnings: tuple[str, ...]) -> tuple[str, ...]:
        return base_candidate_warnings(warnings)

    @staticmethod
    def selected_candidate_index(proposal: RenameProposal) -> int:
        if proposal.selected is None:
            return 0
        for idx, candidate in enumerate(proposal.candidates):
            if candidate == proposal.selected:
                return idx
        return 0

    @staticmethod
    def proposal_query_text(proposal: RenameProposal) -> str:
        if isinstance(proposal, SeriesRenameProposal):
            episodes = tuple(getattr(proposal.parsed, "episodes", ()) or (proposal.parsed.episode,))
            return f"S{proposal.parsed.season:02d}" + "".join(f"E{number:02d}" for number in episodes)
        return proposal.parsed.query_title

    @staticmethod
    def proposal_series_text(proposal: RenameProposal) -> str:
        if isinstance(proposal, SeriesRenameProposal):
            return proposal.parsed.series
        return ""

    @staticmethod
    def status_label(status: str) -> str:
        return {
            "ok": "✅ Vorschlag",
            "manual_review": "⚠️ prüfen",
            "fallback_review": "🟡 Fallback",
            "fallback_ambiguous": "🟠 Fallback prüfen",
            "below_threshold": "🟡 Treffer unter Grenze",
            "conflict": "⚠️ Konflikt",
            "no_match": "❌ kein Treffer",
            "search_timeout": "⚠️ Zeitbudget erreicht",
            "search_partial": "⚠️ Teilergebnis prüfen",
            "not_movie": "🚫 Serie?",
            "not_series": "🚫 keine Serie",
            "needs_season": "⚠️ Staffel fehlt",
            "needs_episode_mapping": "⚠️ Folgen zuordnen",
        }.get(status, status)

    def collect_rename_problems(self, rows: list[int]) -> list[str]:
        problems: list[str] = []
        seen_targets: set[str] = set()
        for row in rows:
            source = Path(self.row_path(row))
            target_name = self.target_name(row)
            if not target_name:
                problems.append(f"{source.name}: kein Zielname angegeben.")
                continue
            requested_suffix = Path(target_name).suffix
            if requested_suffix and requested_suffix.casefold() != source.suffix.casefold():
                problems.append(
                    f"{source.name}: Container-Endung darf im Renamer nicht geändert werden "
                    f"({source.suffix} -> {requested_suffix})."
                )
                continue
            if not requested_suffix:
                target_name += source.suffix
            cleaned = sanitize_filename_part(Path(target_name).stem) + source.suffix
            target = source.with_name(cleaned)
            key = path_compare_key(target)
            if key in seen_targets:
                problems.append(f"{source.name}: Zielname mehrfach in der Liste.")
            seen_targets.add(key)
            if target.exists() and path_compare_key(target) != path_compare_key(source):
                problems.append(f"{source.name}: Ziel existiert bereits: {target.name}")
        return problems

    def known_path_keys(self) -> set[str]:
        return set(self._path_rows)

    def find_row_by_path(self, path: str | Path) -> int | None:
        indexes = self._path_rows.get(path_compare_key(path), ())
        return min((index.row() for index in indexes if index.isValid()), default=None)

    def _remember_path(self, row: int, path: str | Path) -> QPersistentModelIndex:
        index = QPersistentModelIndex(self.table.model().index(row, self.columns.ACCEPT))
        key = path_compare_key(path)
        if key:
            self._path_rows.setdefault(key, []).append(index)
        return index

    def _forget_path(self, row: int, path: str) -> None:
        key = path_compare_key(path)
        remaining = [index for index in self._path_rows.get(key, ()) if index.row() != row]
        if remaining:
            self._path_rows[key] = remaining
        else:
            self._path_rows.pop(key, None)

    def _forget_removed_rows(self, _parent, first: int, last: int) -> None:
        for row in range(first, last + 1):
            item = self.table.item(row, self.columns.ACCEPT)
            meta = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            if isinstance(meta, dict):
                self._forget_path(row, str(meta.get("path") or ""))

    def selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def row_item(self, row: int, col: int) -> QTableWidgetItem:
        item = self.table.item(row, col)
        if item is None:
            item = QTableWidgetItem("")
            self.table.setItem(row, col, item)
        return item

    def set_item(self, row: int, col: int, text: str, *, editable: bool, tooltip: str = "") -> None:
        item = self.row_item(row, col)
        item.setText(text)
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        if tooltip:
            item.setToolTip(tooltip)

    def set_status(self, row: int, text: str) -> None:
        self.set_item(row, self.columns.STATUS, text, editable=False)

    def row_meta(self, row: int) -> dict:
        item = self.row_item(row, self.columns.ACCEPT)
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            data = {"path": "", "proposal": None}
            item.setData(Qt.ItemDataRole.UserRole, data)
        return data

    def row_path(self, row: int) -> str:
        return str(self.row_meta(row).get("path") or "")

    def set_row_path(self, row: int, path: str | Path) -> None:
        meta = self.row_meta(row)
        self._forget_path(row, str(meta.get("path") or ""))
        meta["path"] = str(path)
        self.row_item(row, self.columns.ACCEPT).setData(Qt.ItemDataRole.UserRole, meta)
        self._remember_path(row, path)
        self.set_item(row, self.columns.SOURCE, Path(path).name, editable=False, tooltip=str(path))

    def row_proposal(self, row: int) -> RenameProposal | None:
        proposal = self.row_meta(row).get("proposal")
        return proposal if isinstance(proposal, (MovieRenameProposal, SeriesRenameProposal)) else None

    def set_row_proposal(self, row: int, proposal: RenameProposal) -> None:
        meta = self.row_meta(row)
        meta["proposal"] = proposal
        self.row_item(row, self.columns.ACCEPT).setData(Qt.ItemDataRole.UserRole, meta)

    def row_accepted(self, row: int) -> bool:
        return self.row_item(row, self.columns.ACCEPT).checkState() == Qt.CheckState.Checked

    def set_row_accepted(self, row: int, accepted: bool) -> None:
        self.row_item(row, self.columns.ACCEPT).setCheckState(
            Qt.CheckState.Checked if accepted else Qt.CheckState.Unchecked
        )

    def target_name(self, row: int) -> str:
        source = Path(self.row_path(row))
        raw = self.row_item(row, self.columns.TARGET).text().strip()
        if not raw:
            return ""
        target = Path(raw)
        suffix = target.suffix or source.suffix
        return sanitize_filename_part(target.stem) + suffix
