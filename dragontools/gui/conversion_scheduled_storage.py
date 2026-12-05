"""Persist finished outputs while they are waiting for an automatic move."""
from __future__ import annotations

import os

from PyQt6.QtCore import QSettings

from ..core.scheduled_moves import save_scheduled_output, update_scheduled_run
from ..core.settings_app import APP_NAME, APP_ORG
from ..core.settings_storage import (
    DEFAULT_EPISODE_REPLACEMENT_MODE, SET_KEY_EPISODE_REPLACEMENT_MODE, SET_KEY_MOVE_CONFLICT,
)


def scheduled_run_context(state, schedule, get_target_paths):
    journal = state.job_journal
    if journal is None or schedule.timing is None:
        return None
    return make_scheduled_run(journal.data["run_id"], journal.data["codec"], schedule, get_target_paths())


def make_scheduled_run(run_id, codec, schedule, target_paths):
    settings = QSettings(APP_ORG, APP_NAME)
    return {
        "run_id": run_id,
        "codec": codec,
        "pid": os.getpid(),
        "timing": schedule.timing.value,
        "deadline": schedule.deadline.isoformat() if schedule.deadline else None,
        "conversion_finished": False,
        "target_paths": {key: str(value or "") for key, value in target_paths.items()},
        "conflict_mode": settings.value(SET_KEY_MOVE_CONFLICT, "skip", type=str),
        "episode_replacement_mode": settings.value(
            SET_KEY_EPISODE_REPLACEMENT_MODE, DEFAULT_EPISODE_REPLACEMENT_MODE, type=str,
        ),
    }


def store_scheduled_output(state, input_path, output_path, sidecars, log):
    run = getattr(state, "scheduled_move_run", None)
    if run is None:
        return
    target = state.planned_targets.get(output_path) or state.planned_targets.get(input_path)
    try:
        save_scheduled_output(run, input_path, output_path, sidecars, target)
    except (OSError, ValueError, TypeError) as exc:
        log(f"⚠️ Geplantes Verschieben für den Neustart nicht gespeichert: {exc}", "warn")


def change_scheduled_output(state, log, **changes):
    run = getattr(state, "scheduled_move_run", None)
    if run is None:
        return
    try:
        update_scheduled_run(run["run_id"], **changes)
    except (OSError, ValueError, TypeError) as exc:
        log(f"⚠️ Verschiebeplan konnte nicht aktualisiert werden: {exc}", "warn")
    if changes.get("cancel"):
        state.scheduled_move_run = None


def conversion_move_targets(state, files):
    """Keep provenance in the ordinary MoveJournal, including manual retries."""
    targets = dict(state.planned_targets)
    journal = getattr(state, "job_journal", None)
    run_id = (getattr(journal, "data", {}) or {}).get("run_id") or getattr(state, "job_report_run_id", "")
    scheduled = getattr(state, "scheduled_move_run", None) or {}
    if not (run_id or scheduled):
        return targets
    by_output = {row.get("output_path"): path for path, row in state.run_results.items()}
    for path in files:
        original = by_output.get(path)
        if original is None:
            continue
        old = targets.get(path)
        entry = dict(old) if isinstance(old, dict) else {"target": str(old or "")}
        if run_id:
            entry["job_origin"] = {"run_id": run_id, "input_path": original}
        if scheduled:
            entry["schedule_run_id"] = scheduled["run_id"]
        targets[path] = entry
    return targets
