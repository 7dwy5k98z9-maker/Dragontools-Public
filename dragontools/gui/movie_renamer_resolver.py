# -*- coding: utf-8 -*-
"""Metadata worker and lifecycle coordinator for the renamer GUI."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PyQt6.QtCore import QSettings, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import QMessageBox, QWidget, QApplication
from ..core.movie_renamer import build_rename_proposal, parse_movie_release_name
from ..core.movie_renamer_models import MovieRenameProposal, SeriesRenameProposal
from ..core.online_metadata import (
    OnlineMetadataAuthError,
    OnlineMetadataConfig,
    OnlineMetadataError,
    client_from_config,
    config_from_settings,
)
from ..core.renamer_lookup_scope import RenamerLookup, RenamerLookupInterrupted
from ..core.online_metadata_service import CompositeMetadataClient
from ..core.settings_access import settings_bool
from .movie_renamer_job_queue import RenamerResolveJobQueue
from .movie_renamer_resolve_search import MovieRenamerResolveSearchMixin
from .movie_renamer_resolve_runtime import RenamerResolveRuntimeMixin


class MovieRenameResolveThread(QThread):
    proposal_ready = pyqtSignal(str, int, object)
    failed = pyqtSignal(str)

    def __init__(
        self, jobs: list[tuple], config: OnlineMetadataConfig, parent: QWidget | None = None, *, cooldowns=None,
    ) -> None:
        super().__init__(parent)
        self._jobs = RenamerResolveJobQueue(jobs)
        self._config = config
        self.retry_preferred_provider = False
        self._provider_cooldowns = cooldowns if cooldowns is not None else {}

    def enqueue_priority(self, jobs: list[tuple]) -> int:
        return self._jobs.prepend(jobs)

    def cancel_paths(self, paths: list[str]) -> int:
        return self._jobs.cancel_paths(paths)

    def requestInterruption(self) -> None:
        self._jobs.close()
        super().requestInterruption()

    def run(self) -> None:
        try:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="Renamer-Provider") as executor:
                self._resolve_jobs(executor)
        except OnlineMetadataError as exc:
            self._jobs.close()
            self.failed.emit(str(exc))
        except Exception as exc:
            self._jobs.close()
            self.failed.emit(f"Unerwarteter Fehler bei der Metadaten-Suche: {exc}")
        finally:
            self._jobs.close()

    def _resolve_jobs(self, executor) -> None:
        clients = {}
        while not self.isInterruptionRequested():
            job = self._jobs.take()
            if job is None:
                return
            lookup = RenamerLookup(
                executor, self._provider_cooldowns, self._jobs.should_pause,
                self._jobs.wait_for_pause,
            )
            try:
                with lookup.activate():
                    proposal = self._resolve_job(job, clients)
            except RenamerLookupInterrupted:
                proposal = None
            if self._jobs.complete(job) and not self.isInterruptionRequested() and proposal is not None:
                if (lookup.limited or lookup.unavailable_providers) and isinstance(
                    proposal, (MovieRenameProposal, SeriesRenameProposal),
                ):
                    warnings = list(proposal.warnings)
                    if lookup.limited:
                        warnings.append("Die Suche erreichte ihr Zeitbudget.")
                    if lookup.unavailable_providers:
                        providers = ", ".join(sorted(lookup.unavailable_providers))
                        warnings.append(f"Suche bei {providers} nicht vollständig abgeschlossen.")
                    status = {
                        "no_match": "search_timeout" if lookup.limited else "search_partial",
                        "ok": "search_partial",
                    }.get(proposal.status, proposal.status)
                    proposal = replace(
                        proposal, status=status, warnings=tuple(warnings),
                    )
                request_id = int(job[-1]) if len(job) > 6 else 0
                self.proposal_ready.emit(str(job[1]), request_id, proposal)

    def _resolve_job(self, job, clients):
        path = str(job[1])
        force_kind = str((job[2] if len(job) > 2 else "") or "").strip().lower() or None
        query_override = str((job[3] if len(job) > 3 else "") or "").strip() or None
        # Older seven-field jobs have no episode override.
        episode_override = job[6] if len(job) > 7 else None
        parsed = parse_movie_release_name(path)
        use_series = force_kind == "series" or (force_kind != "movie" and parsed.is_probable_series)
        kind = "series" if use_series else "movie"
        if kind not in clients:
            clients[kind] = client_from_config(self._config, kind)
            if isinstance(clients[kind], CompositeMetadataClient):
                clients[kind].retry_preferred_provider = self.retry_preferred_provider
        return build_rename_proposal(
            path,
            movie_client=clients.get("movie"),
            series_client=clients.get("series"),
            series_query_override=query_override if use_series else None,
            movie_query_override=query_override if not use_series else None,
            force_kind=force_kind,
            show_all_candidates=bool(job[4]) if len(job) > 4 else False,
            series_season_override=job[5] if len(job) > 5 else None,
            series_episode_override=episode_override,
            year_override=job[7] if len(job) > 8 else None,
        )


class MovieRenamerResolveCoordinator(RenamerResolveRuntimeMixin, MovieRenamerResolveSearchMixin):
    def __init__(self, owner, settings: QSettings, table_controller, view) -> None:
        self.owner = owner
        self.settings = settings
        self.table_controller = table_controller
        self.view = view
        self.thread: MovieRenameResolveThread | None = None
        self.auto_resolve_pending = False
        self.is_automatic = False
        self._request_versions: dict[str, int] = {}
        self._pending_versioned_jobs = {}
        self._provider_cooldowns = {}
        self._utility_start_owner = None
        self._utility_start_cancelled = False
        self._shutdown_requested = False

    def resolve_all(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            QMessageBox.information(self.owner, "Metadaten-Suche", "Die Vorschlagssuche läuft bereits.")
            return
        jobs = [
            (row, self.table_controller.row_path(row), self.table_controller.row_search_kind(row),
             self.table_controller.current_search_text([row], kind=self.table_controller.row_search_kind(row)), False,
             self.table_controller.row_season_override(row),
             self.table_controller.row_episode_override(row))
            for row in range(self.view.table.rowCount())
            if self.table_controller.row_path(row)
        ]
        if not jobs:
            QMessageBox.information(self.owner, "Renamer", "Bitte zuerst Video-Dateien hinzufügen.")
            return
        self.start_jobs(jobs, automatic=False)

    def schedule_new(self) -> None:
        self.auto_resolve_pending = True
        QTimer.singleShot(0, self.resolve_new)

    def resolve_new(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.auto_resolve_pending = True
            return
        jobs: list[tuple] = []
        for row in range(self.view.table.rowCount()):
            path = self.table_controller.row_path(row)
            if not path or self.table_controller.row_proposal(row) is not None:
                continue
            if self.table_controller.row_item(row, self.table_controller.columns.STATUS).text() != "bereit":
                continue
            jobs.append((
                row, path, self.table_controller.row_search_kind(row),
                self.table_controller.current_search_text([row], kind=self.table_controller.row_search_kind(row)), False,
                self.table_controller.row_season_override(row),
                self.table_controller.row_episode_override(row),
            ))
        self.auto_resolve_pending = False
        if jobs:
            self.start_jobs(jobs, automatic=True)

    def _resolve_config(self):
        return config_from_settings(self.settings, require_enabled=False)

    def _create_resolve_thread(self, jobs, config):
        worker = MovieRenameResolveThread(jobs, config, QApplication.instance(), cooldowns=self._provider_cooldowns)
        worker.retry_preferred_provider = settings_bool(self.settings, "renamer/preferred_provider_retry", False)
        return worker
