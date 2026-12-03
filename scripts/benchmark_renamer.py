"""Measure the Renamer with local files and simulated provider responses."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QMessageBox

from dragontools.core import sidecar_journal
from dragontools.core.general_rename import apply_general_rename, preview_general_rename
from dragontools.core.online_metadata import OnlineMetadataConfig, TheTvdbClient, TmdbClient
from dragontools.core.online_metadata_service import CompositeMetadataClient
from dragontools.gui import (
    movie_renamer_actions, movie_renamer_folder_intake, movie_renamer_resolver, movie_renamer_widget,
)
from dragontools.rules import renamer_rules, rule_loader


PROVIDER_CONFIG = OnlineMetadataConfig(
    movie_provider="both", movie_preferred_provider="tmdb",
    tmdb_enabled=True, tmdb_read_token="example-token",
    tvdb_enabled=True, tvdb_bearer_token="example-token", cache_enabled=True,
)


def _wait_for(app, done, label):
    deadline = perf_counter() + 300
    while not done():
        if perf_counter() >= deadline:
            raise RuntimeError(f"Zeitlimit im Benchmark: {label}")
        app.processEvents()
        sleep(0.001)
    app.processEvents()


def _lookup(app, widget, cache, *, latency_s, slow_first_s=0):
    calls = Counter()
    received = []
    resolver = widget._resolver
    apply_proposal = resolver.on_proposal_ready

    def search_response(provider, url, _headers, _timeout):
        parsed = urlsplit(url)
        expected_endpoint = "/3/search/movie" if provider == "TMDB" else "/v4/search"
        if parsed.path != expected_endpoint:
            raise ValueError(f"Unerwarteter Benchmark-Endpunkt: {parsed.path}")
        calls[provider] += 1
        delay = slow_first_s if provider == "TheTVDB" and calls[provider] == 1 and slow_first_s else latency_s
        sleep(delay)
        query = parse_qs(parsed.query)["query"][0]
        movie_id = int(query.rsplit(maxsplit=1)[-1]) + 1
        if provider == "TMDB":
            return {"results": [{"id": movie_id, "title": query, "release_date": "2024-01-01"}]}
        return {"data": [{"tvdb_id": str(movie_id), "name": query, "year": "2024"}]}

    def client(config, kind):
        if kind != "movie":
            raise ValueError(f"Unerwarteter Medientyp im Film-Benchmark: {kind}")
        return CompositeMetadataClient((
            TmdbClient(config, cache_dir=cache / "tmdb",
                       http_get=lambda *args: search_response("TMDB", *args)),
            TheTvdbClient(config, cache_dir=cache / "thetvdb",
                          http_get=lambda *args: search_response("TheTVDB", *args),
                          http_post=reject_post),
        ))

    def reject_post(*_args):
        raise ValueError("Unerwartete TheTVDB-Anmeldung im Benchmark.")

    def on_proposal(*args):
        apply_proposal(*args)
        received.append(perf_counter())

    with (patch.object(resolver, "_resolve_config", return_value=PROVIDER_CONFIG),
          patch.object(movie_renamer_resolver, "client_from_config", side_effect=client),
          patch.object(resolver, "on_proposal_ready", side_effect=on_proposal)):
        started = perf_counter()
        widget.resolve_proposals()
        _wait_for(app, lambda: resolver.thread is None, "Vorschlagssuche")
        elapsed = perf_counter() - started

    if len(received) != widget.table.rowCount():
        raise RuntimeError(f"Vorschlagssuche unvollständig: {widget.status_lbl.text()}")
    return {
        "first_s": received[0] - started,
        "last_s": received[-1] - started,
        "finished_s": elapsed,
        "tmdb_requests": calls["TMDB"],
        "tvdb_requests": calls["TheTVDB"],
    }


def _run(app, root, size, *, latency_s, slow_first_s):
    folder = root / "media"
    folder.mkdir(parents=True)
    targets = []
    for index in range(size):
        title = f"Fixture Film {index:04d} (2024)"
        source = folder / f"{title}.1080p.WEB-DL.x264-GROUP.mkv"
        source.write_bytes(b"benchmark video")
        source.with_suffix(".de.srt").write_bytes(b"benchmark subtitle")
        source.with_suffix(".nfo").write_bytes(b"<movie/>")
        targets.append(folder / f"{title}.mkv")

    settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
    with patch.object(movie_renamer_widget, "QSettings", return_value=settings):
        widget = movie_renamer_widget.MovieRenamerWidget()
    widget.show()
    app.processEvents()
    try:
        # Time admission separately, then trigger the same resolver explicitly.
        walk = movie_renamer_folder_intake.iter_video_files_in_folder
        walk_s = 0.0

        def timed_walk(path, **kwargs):
            nonlocal walk_s
            started = perf_counter()
            try:
                return walk(path, **kwargs)
            finally:
                walk_s += perf_counter() - started

        started = perf_counter()
        with (patch.object(widget._resolver, "schedule_new"),
              patch.object(movie_renamer_folder_intake, "iter_video_files_in_folder", timed_walk)):
            widget.add_paths([str(folder)])
            _wait_for(app, lambda: not widget._actions.intake.busy, "Ordneraufnahme")
        admission_s = perf_counter() - started
        if widget.table.rowCount() != size:
            raise RuntimeError(f"Ordneraufnahme unvollständig: {widget.status_lbl.text()}")

        cold = _lookup(app, widget, root / "cache", latency_s=latency_s)
        warm = _lookup(app, widget, root / "cache", latency_s=latency_s)
        slow = _lookup(app, widget, root / "slow-cache", latency_s=latency_s, slow_first_s=slow_first_s)
        if warm["tmdb_requests"] or warm["tvdb_requests"]:
            raise RuntimeError("Die warme Suche hat den vorbereiteten Cache nicht verwendet.")

        table = widget._table_controller
        for row, target in enumerate(targets):
            proposal = table.row_proposal(row)
            if proposal is None or proposal.target_name != target.name:
                raise RuntimeError(f"Unerwarteter Zielvorschlag in Zeile {row + 1}.")
            table.set_row_accepted(row, True)

        started = perf_counter()
        prepare = table.collect_rename_problems
        checks_s = 0.0

        def timed_checks(rows):
            nonlocal checks_s
            before = perf_counter()
            try:
                return prepare(rows)
            finally:
                checks_s += perf_counter() - before

        with patch.object(table, "collect_rename_problems", timed_checks):
            widget.execute_rename()
            _wait_for(app, lambda: not widget._actions.commit.busy, "Umbenennen")
        rename_s = perf_counter() - started
        expected = {target.with_suffix(suffix) for target in targets for suffix in (".mkv", ".de.srt", ".nfo")}
        if set(folder.iterdir()) != expected or widget.table.rowCount():
            raise RuntimeError(f"Umbenennen unvollständig: {widget.status_lbl.text()}")
        return {
            "admission_s": admission_s, "walk_s": walk_s,
            "cold": cold, "warm": warm, "slow": slow, "rename_s": rename_s, "checks_s": checks_s,
        }
    finally:
        for worker in widget.iter_shutdown_workers():
            worker.requestInterruption()
            worker.wait()
        app.processEvents()
        widget.close()
        widget.deleteLater()


def _median_results(runs):
    return {
        "admission_s": median(run["admission_s"] for run in runs),
        "walk_s": median(run["walk_s"] for run in runs),
        "search": {
            scenario: {key: median(run[scenario][key] for run in runs) for key in runs[0][scenario]}
            for scenario in ("cold", "warm", "slow")
        },
        "rename_s": median(run["rename_s"] for run in runs),
        "checks_s": median(run["checks_s"] for run in runs),
    }


def _general_rename(root, size):
    root.mkdir()
    paths = [root / f"source-{index:04d}.mkv" for index in range(size)]
    for path in paths:
        path.write_bytes(b"benchmark media")

    def substitute(stem):
        return stem.replace("source-", "target-", 1), 1

    times = {}
    for phase in ("first_preview_s", "second_preview_s"):
        start = perf_counter()
        rows = preview_general_rename(paths, substitute, should_stop=lambda: False)
        times[phase] = perf_counter() - start
    start = perf_counter()
    results = [apply_general_rename(row) for row in rows]
    times["rename_s"] = perf_counter() - start
    if any(row.status != "done" for row in results):
        failed = next(row for row in results if row.status != "done")
        raise RuntimeError(f"Allgemeines Umbenennen unvollständig: {failed.detail}")
    return times


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[10, 100])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--latency-ms", type=int, default=20, help="Latenz je simuliertem HTTP-Aufruf")
    parser.add_argument("--slow-first-ms", type=int, default=800, help="Latenz der ersten TheTVDB-Anfrage im langsamen Lauf")
    parser.add_argument("--work-dir", type=Path, help="Ordner für temporäre Benchmark-Dateien")
    args = parser.parse_args()
    if min(args.sizes) < 1 or args.repeats < 1 or min(args.latency_ms, args.slow_first_ms) < 0:
        parser.error("Dateizahlen und Wiederholungen müssen positiv sein, Latenzen dürfen null sein.")

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication([])
    with TemporaryDirectory(prefix="dragontools-renamer-bench-", dir=args.work_dir) as directory:
        root = Path(directory).resolve()
        rules_dir = root / "rules"
        rules_dir.mkdir()
        with (patch.object(rule_loader, "_rules_dir", return_value=rules_dir),
              patch.object(renamer_rules, "_RULES_CACHE", None),
              patch.object(sidecar_journal, "app_documents_dir", return_value=root / "journals"),
              patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
              patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok),
              patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok),
              patch.object(movie_renamer_actions, "dispatch_after_rename")):
            measurements = {}
            for index, size in enumerate(args.sizes):
                runs = [
                    _run(app, root / f"{index}-{repeat}", size, latency_s=args.latency_ms / 1000,
                         slow_first_s=args.slow_first_ms / 1000)
                    for repeat in range(args.repeats)
                ]
                measurements[size] = _median_results(runs)
                general = [_general_rename(root / f"general-{index}-{repeat}", size)
                           for repeat in range(args.repeats)]
                measurements[size]["general_rename"] = {
                    key: median(run[key] for run in general) for key in general[0]
                }
    print(json.dumps({"settings": vars(args), "median_by_size": measurements}, indent=2, default=str))


if __name__ == "__main__":
    main()
