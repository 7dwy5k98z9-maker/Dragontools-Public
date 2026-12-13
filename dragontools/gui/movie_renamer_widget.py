# -*- coding: utf-8 -*-
"""Movie/series renamer widget.

The widget is intentionally a thin Qt orchestrator.  View construction,
table/proposal state, metadata lifecycle, and filesystem rename actions live in
focused collaborators so this class does not grow back into a GUI God Object.
"""
from __future__ import annotations

from PyQt6.QtCore import QSettings, QSize
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ..core.settings_app import APP_NAME, APP_ORG
from .movie_renamer_actions import MovieRenamerActionController
from .movie_renamer_resolver import MovieRenamerResolveCoordinator
from .movie_renamer_table_controller import (
    MovieRenamerTableController,
    RenamerColumns,
)
from .movie_renamer_view import MovieRenamerView
from .movie_renamer_completeness_runtime import MovieRenamerCompletenessController


class MovieRenamerWidget(QWidget):
    COL_ACCEPT = RenamerColumns.ACCEPT
    COL_STATUS = RenamerColumns.STATUS
    COL_TYPE = RenamerColumns.TYPE
    COL_SOURCE = RenamerColumns.SOURCE
    COL_QUERY = RenamerColumns.QUERY
    COL_SERIES = RenamerColumns.SERIES
    COL_YEAR = RenamerColumns.YEAR
    COL_MATCH = RenamerColumns.MATCH
    COL_PROVIDER = RenamerColumns.PROVIDER
    COL_SCORE = RenamerColumns.SCORE
    COL_TARGET = RenamerColumns.TARGET
    COL_HINTS = RenamerColumns.HINTS

    def __init__(self, parent: QWidget | None = None, *, choose_converter=None) -> None:
        super().__init__(parent)
        # The renamer is a scrollable tab page.  No child control is allowed to
        # turn a transient content width into a QMainWindow minimum width.
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.settings = QSettings(APP_ORG, APP_NAME)
        self.choose_converter = choose_converter
        self._view = MovieRenamerView(self, RenamerColumns, self.settings)
        self._bind_view_attributes()
        self._table_controller = MovieRenamerTableController(self.table)
        self._resolver = MovieRenamerResolveCoordinator(
            self,
            self.settings,
            self._table_controller,
            self._view,
        )
        self._actions = MovieRenamerActionController(
            self,
            self._view,
            self._table_controller,
            self._resolver,
        )
        self._completeness = MovieRenamerCompletenessController(self, self._table_controller)
        self._connect_actions()

    def _bind_view_attributes(self) -> None:
        # Keep the public/widget attribute surface stable for callers and tests.
        for name in (
            "add_files_btn",
            "add_folder_btn",
            "metadata_browser_btn",
            "check_season_btn",
            "check_series_btn",
            "resolve_btn",
            "manual_series_search_btn",
            "manual_movie_search_btn",
            "show_all_candidates_btn",
            "edit_search_btn",
            "edit_season_btn",
            "edit_episode_btn",
            "edit_year_btn",
            "accept_selected_btn",
            "accept_safe_btn",
            "reject_selected_btn",
            "rename_btn",
            "remove_btn",
            "clear_btn",
            "table",
            "status_lbl",
            "columns_btn",
        ):
            setattr(self, name, getattr(self._view, name))

    def _connect_actions(self) -> None:
        self.add_files_btn.clicked.connect(self._actions.choose_files)
        self.add_folder_btn.clicked.connect(self._actions.choose_folder)
        self.metadata_browser_btn.clicked.connect(self._actions.open_metadata_browser)
        self.check_season_btn.clicked.connect(self.check_season_completeness)
        self.check_series_btn.clicked.connect(self.check_series_completeness)
        self.resolve_btn.clicked.connect(self.resolve_proposals)
        self.manual_series_search_btn.clicked.connect(self._actions.manual_series_search)
        self.manual_movie_search_btn.clicked.connect(self._actions.manual_movie_search)
        self.show_all_candidates_btn.clicked.connect(self._actions.show_all_candidates)
        self.edit_search_btn.clicked.connect(self._actions.edit_search_query)
        self.edit_season_btn.clicked.connect(self._actions.edit_selected_season)
        self.edit_episode_btn.clicked.connect(self._actions.edit_selected_episode)
        self.edit_year_btn.clicked.connect(self._actions.edit_selected_year)
        self.accept_selected_btn.clicked.connect(self.accept_selected)
        self.accept_safe_btn.clicked.connect(self.accept_safe)
        self.reject_selected_btn.clicked.connect(self.reject_selected)
        self.rename_btn.clicked.connect(self.execute_rename)
        self._view.rename_and_enqueue_btn.clicked.connect(lambda: self._actions.execute_rename(enqueue=True))
        self.remove_btn.clicked.connect(self.remove_selected)
        self.clear_btn.clicked.connect(self.clear)
        self.table.paths_dropped.connect(self.add_paths)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    # ---- public user actions -------------------------------------------------
    def add_paths(self, paths: list[str]) -> None:
        self._actions.add_paths(paths)

    def check_season_completeness(self):
        if not self._actions.commit.busy:
            return self._completeness.open()

    def check_series_completeness(self):
        if not self._actions.commit.busy:
            return self._completeness.open(whole_series=True)

    def resolve_proposals(self) -> None:
        if self._actions.commit.busy:
            return
        self._actions.prompt_missing_seasons()
        self._resolver.resolve_all()

    def accept_selected(self) -> None:
        self._actions.accept_selected()

    def accept_safe(self) -> None:
        self._actions.accept_safe()

    def reject_selected(self) -> None:
        self._actions.reject_selected()

    def execute_rename(self) -> None:
        self._actions.execute_rename()

    def remove_selected(self) -> None:
        self._actions.remove_selected()

    def clear(self) -> None:
        self._actions.clear()

    # ---- lifecycle -----------------------------------------------------------
    def iter_shutdown_workers(self) -> tuple:
        return (self._resolver.iter_shutdown_workers() + self._actions.commit.iter_shutdown_workers()
                + self._actions.intake.iter_shutdown_workers() + self._completeness.iter_shutdown_workers())

    def closeEvent(self, event) -> None:
        if not self._completeness.shutdown():
            event.ignore()
            return
        if not self._actions.commit.shutdown():
            event.ignore()
            return
        if not self._actions.intake.shutdown():
            event.ignore()
            return
        self._resolver.shutdown()
        super().closeEvent(event)
