# -*- coding: utf-8 -*-
"""User actions and filesystem commit for the renamer GUI."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox

from ..core.movie_renamer import rename_movie_file
from ..core.move_companion_discovery import RenameCompanionIndex
from ..core.path_syntax import VIDEO_EXTENSIONS, path_compare_key
from .jellyfin_refresh_dispatch import dispatch_after_rename
from .movie_renamer_commit_runtime import MovieRenamerCommitCoordinator
from .movie_renamer_folder_intake import MovieRenamerFolderIntake
from .movie_renamer_search_actions import MovieRenamerSearchActionsMixin
from .movie_renamer_season_prompt import MovieRenamerSeasonPromptMixin
from .movie_renamer_year_edit import MovieRenamerYearPromptMixin


class MovieRenamerActionController(MovieRenamerYearPromptMixin, MovieRenamerSeasonPromptMixin, MovieRenamerSearchActionsMixin):
    def __init__(self, owner, view, table_controller, resolver) -> None:
        self.owner = owner
        self.view = view
        self.table_controller = table_controller
        self.resolver = resolver
        self.commit = MovieRenamerCommitCoordinator(owner, view, table_controller, resolver)
        self.intake = MovieRenamerFolderIntake(owner, view, self._add_scanned_paths)

    def add_paths(self, paths: list[str]) -> None:
        if not self.commit.busy:
            self.intake.add(paths)

    def _add_scanned_paths(self, expanded: list[str], ignored: int, read_errors: int) -> None:
        paths = []
        existing = self.table_controller.known_path_keys()
        for raw in expanded:
            path = Path(raw)
            key = path_compare_key(path)
            if key in existing:
                continue
            paths.append(path)
            existing.add(key)

        added_rows = self.table_controller.add_rows(paths)
        message = f"{len(added_rows)} Datei(en) hinzugefügt."
        if ignored:
            message += f" {ignored} Eintrag/Einträge ignoriert."
        if read_errors:
            message += f" {read_errors} Pfad(e) konnten nicht gelesen werden."
        self.view.status_lbl.setText(message)
        if added_rows:
            self.prompt_missing_seasons(added_rows)
            self.resolver.schedule_new()

    def choose_files(self) -> None:
        patterns = " ".join(f"*{suffix}" for suffix in sorted(VIDEO_EXTENSIONS))
        paths, _ = QFileDialog.getOpenFileNames(
            self.owner,
            "Videodateien auswählen",
            "",
            f"Videodateien ({patterns});;Alle Dateien (*)",
        )
        if paths:
            self.add_paths(paths)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self.owner, "Ordner auswählen")
        if folder:
            self.add_paths([folder])


    def open_metadata_browser(self) -> None:
        """Open provider-first metadata mapping and import explicit proposals."""
        from ..core.renamer_metadata_browser import build_explicit_rename_proposal
        from .movie_renamer_metadata_browser import MovieRenamerMetadataBrowserDialog

        try:
            dialog = MovieRenamerMetadataBrowserDialog(self.owner.settings, self.owner)
        except Exception as exc:
            QMessageBox.warning(
                self.owner,
                "Metadaten-Browser",
                f"Metadaten-Browser konnte nicht geöffnet werden.\n\n{exc}",
            )
            return
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        mappings = list(dialog.mappings)
        if not mappings:
            return

        paths = [str(mapping.source_path) for mapping in mappings]
        # A stale automatic/manual resolve job must never overwrite an explicit
        # provider/episode mapping after the browser closes.
        self.resolver.invalidate_paths(paths)

        imported = 0
        failed: list[str] = []
        for mapping in mappings:
            try:
                proposal = build_explicit_rename_proposal(mapping)
            except Exception as exc:
                failed.append(f"{Path(mapping.source_path).name}: {exc}")
                continue
            row = self.table_controller.find_row_by_path(mapping.source_path)
            if row is None:
                row = self.table_controller.add_row(Path(mapping.source_path))
            self.table_controller.on_proposal_ready(row, proposal)
            self.table_controller.set_row_accepted(row, True)
            self.table_controller.set_status(
                row, "⚠️ Konflikt" if proposal.target_exists else "✅ explizit"
            )
            imported += 1

        message = f"{imported} explizite Metadaten-Zuordnung(en) in den Renamer übernommen."
        if failed:
            message += f" {len(failed)} Zuordnung(en) konnten nicht übernommen werden."
            QMessageBox.warning(
                self.owner,
                "Metadaten-Browser",
                message + "\n\n" + "\n".join(failed[:10]),
            )
        self.view.status_lbl.setText(message)

    def accept_selected(self) -> None:
        rows = self.table_controller.selected_rows()
        if not rows:
            QMessageBox.information(
                self.owner,
                "Auswahl akzeptieren",
                "Bitte zuerst eine oder mehrere Zeilen markieren.",
            )
            return
        for row in rows:
            if self.table_controller.row_proposal(row) is not None:
                self.table_controller.set_row_accepted(row, True)
                self.table_controller.set_status(row, "✅ akzeptiert")
        self.view.status_lbl.setText(f"{len(rows)} Zeile(n) akzeptiert.")

    def accept_safe(self) -> None:
        count = 0
        for row in range(self.view.table.rowCount()):
            proposal = self.table_controller.row_proposal(row)
            if proposal and proposal.can_auto_accept:
                self.table_controller.set_row_accepted(row, True)
                self.table_controller.set_status(row, "✅ sicher")
                count += 1
        self.view.status_lbl.setText(f"{count} sichere Vorschläge akzeptiert.")

    def reject_selected(self) -> None:
        rows = self.table_controller.selected_rows()
        if not rows:
            QMessageBox.information(
                self.owner,
                "Auswahl ablehnen",
                "Bitte zuerst eine oder mehrere Zeilen markieren.",
            )
            return
        for row in rows:
            self.table_controller.set_row_accepted(row, False)
            self.table_controller.set_status(row, "🚫 abgelehnt")
        self.view.status_lbl.setText(f"{len(rows)} Zeile(n) abgelehnt.")

    def execute_rename(self, *, enqueue: bool = False) -> None:
        if self.intake.busy:
            return
        companion_index = RenameCompanionIndex()

        def rename(source, target_name):
            return rename_movie_file(source, target_name, companion_index=companion_index)

        if not enqueue:
            self.commit.execute(self._prepare_rename, rename, dispatch_after_rename)
            return
        choose = self.owner.choose_converter
        handoff = choose() if callable(choose) else None
        if handoff is None:
            return

        def dispatch(renamed, log, **options):
            try:
                dispatch_after_rename(renamed, log, **options)
            finally:
                handoff([str(target) for _, target in renamed])

        self.commit.execute(self._prepare_rename, rename, dispatch)

    def _prepare_rename(self) -> tuple:
        rows = [
            row
            for row in range(self.view.table.rowCount())
            if self.table_controller.row_accepted(row)
        ]
        if not rows:
            QMessageBox.information(self.owner, "Umbenennung", "Keine akzeptierten Vorschläge vorhanden.")
            return ()

        problems = self.table_controller.collect_rename_problems(rows)
        if problems:
            QMessageBox.warning(self.owner, "Umbenennung nicht möglich", "\n".join(problems[:12]))
            return ()

        reply = QMessageBox.question(
            self.owner,
            "Umbenennung ausführen",
            f"{len(rows)} Datei(en) werden im aktuellen Ordner umbenannt.\n\nFortfahren?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return ()
        return tuple(
            (self.table_controller.row_path(row), self.table_controller.target_name(row))
            for row in rows
        )

    def remove_selected(self) -> None:
        if self.commit.busy:
            return
        rows = self.table_controller.selected_rows()
        paths = [self.table_controller.row_path(row) for row in rows]
        self.resolver.invalidate_paths(paths)
        for row in sorted(rows, reverse=True):
            self.view.table.removeRow(row)
        self.view.status_lbl.setText(f"{len(rows)} Eintrag/Einträge entfernt.")

    def clear(self) -> None:
        if self.commit.busy:
            return
        self.intake.cancel()
        paths = [
            self.table_controller.row_path(row)
            for row in range(self.view.table.rowCount())
        ]
        self.resolver.invalidate_paths(paths)
        self.view.table.setRowCount(0)
        self.view.status_lbl.setText("Liste geleert.")
