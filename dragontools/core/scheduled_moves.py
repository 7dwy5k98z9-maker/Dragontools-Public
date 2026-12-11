"""Durable waiting phase before the existing MoveJournal takes ownership."""
from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from ..rules.move_rules import is_planned_move_target_valid, planned_target_dir
from .file_update_lock import file_update_lock
from .journal_runtime import recovery_may_run
from .json_io import atomic_write_json
from .move_journal_storage import read_active_move_journals
from .path_defaults import app_documents_dir
from .path_syntax import path_compare_key
from .transaction_identity import local_change_stamp, move_path_receipt, object_identity, receipt_matches, same_object

_FORMAT = "DragonToolsScheduledMove"


def _folder(root):
    return app_documents_dir(root) / "ScheduledMoves"


def _path(run_id, root):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", run_id):
        raise ValueError("Ungültige ID für einen Verschiebeplan.")
    return _folder(root) / f"{run_id}.json"


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or data.get("format") != _FORMAT or data.get("version") != 1:
        raise ValueError(f"Unbekannter Verschiebeplan: {path.name}")
    if data.get("run_id") != path.stem or not isinstance(data.get("files"), dict):
        raise ValueError(f"Ungültiger Verschiebeplan: {path.name}")
    if data.get("deadline") and datetime.fromisoformat(data["deadline"]).tzinfo is not None:
        raise ValueError(f"Verschiebezeitpunkt muss lokale Rechnerzeit verwenden: {path.name}")
    return data


def scheduled_move_runs(root=None):
    runs = []
    for path in sorted(_folder(root).glob("*.json")):
        try:
            data = _read(path)
        except (OSError, ValueError, TypeError):
            continue
        if data and data["files"]:
            runs.append(data)
    return runs


def _anchor(path):
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            resolved = candidate.resolve(strict=True)
            return {"path": str(resolved), "identity": object_identity(resolved)}
    raise OSError(f"Zielordner nicht erreichbar: {path}")


def _planned_snapshot(entry, source):
    target = planned_target_dir(entry)
    if target is None:
        return {"plan": {}, "target": "", "anchor": None}
    path = Path(target).resolve()
    expected_destination = path / Path(source).name
    destination = move_path_receipt(expected_destination) if expected_destination.exists() else None
    plan = deepcopy(entry) if isinstance(entry, dict) else {}
    plan["target"] = str(path)
    return {"plan": plan, "target": str(path), "anchor": _anchor(path), "destination": destination}


def _base_anchors(paths):
    anchors = {}
    for key, base in paths.items():
        if base:
            try:
                path = Path(base).resolve()
                anchors[key] = {"base": str(path), **_anchor(path)}
            except (OSError, RuntimeError):
                continue
    return anchors


def save_scheduled_output(run, input_path, output_path, sidecars, target, *, root=None):
    path = _path(run["run_id"], root)
    source = str(Path(output_path).absolute())
    receipt = move_path_receipt(source)
    if receipt["kind"] != "file":
        raise OSError(f"Geplantes Verschieben benötigt eine reguläre Videodatei: {source}")
    companions = {}
    for item in sidecars:
        try:
            companions[str(Path(item).absolute())] = move_path_receipt(item)
        except OSError:
            companions[str(Path(item).absolute())] = None
    try:
        planned = _planned_snapshot(target, source)
    except (OSError, RuntimeError):
        destination = str(Path(planned_target_dir(target)).absolute())
        planned = {"plan": {"target": destination}, "target": destination, "anchor": None}
    record = {
        "input_path": input_path, "source": source, "receipt": receipt, "companions": companions,
        "change_stamp": local_change_stamp(source, receipt),
        **planned,
    }
    with file_update_lock(path, timeout_s=0.25):
        data = _read(path)
        if data is None:
            data = {"format": _FORMAT, "version": 1, **run, "files": {},
                    "base_anchors": _base_anchors(run["target_paths"])}
        data["files"][path_compare_key(source)] = record
        atomic_write_json(path, data)


def update_scheduled_run(run_id, *, remove=(), finished=False, cancel=False, root=None):
    path = _path(run_id, root)
    if not path.exists():
        return
    keys = {path_compare_key(item) for item in remove}
    with file_update_lock(path, timeout_s=0.25):
        data = _read(path)
        if data is None:
            return
        if cancel:
            data["files"].clear()
        else:
            for key, row in list(data["files"].items()):
                if key in keys or path_compare_key(row["input_path"]) in keys:
                    del data["files"][key]
        if finished:
            data["conversion_finished"] = True
        if data["files"]:
            atomic_write_json(path, data)
        else:
            path.unlink(missing_ok=True)


def update_scheduled_target(run_id, source, target, *, root=None):
    path = _path(run_id, root)
    if not path.exists():
        return
    with file_update_lock(path, timeout_s=0.25):
        run = _read(path)
        row = run["files"].get(path_compare_key(source)) if run else None
        if row is not None:
            row.update(_planned_snapshot(target, row["source"]))
            atomic_write_json(path, run)


def scheduled_due(run, now):
    due = run.get("deadline")
    return not due or now >= datetime.fromisoformat(due)


def claim_scheduled_run(run_id, *, root=None, raise_if_busy=False):
    path = _path(run_id, root)
    with file_update_lock(path, timeout_s=0.25):
        run = _read(path)
        if run is None:
            return None
        if not recovery_may_run(run, path):
            if raise_if_busy:
                raise BlockingIOError("Der Verschiebeplan ist bereits in einem anderen Vorgang aktiv.")
            return None
        run["pid"] = os.getpid()
        atomic_write_json(path, run)
        return run


def release_scheduled_run(run_id, *, root=None):
    path = _path(run_id, root)
    if path.exists():
        with file_update_lock(path, timeout_s=0.25):
            run = _read(path)
            if run is not None and run.get("pid") == os.getpid():
                run["pid"] = 0
                atomic_write_json(path, run)


def scheduled_entry_error(entry, target=None, *, source_receipt=None):
    if source_receipt is not None and source_receipt != entry["receipt"]:
        return "Die Videodatei wurde seit der Planung verändert."
    if not receipt_matches(entry["source"], entry["receipt"]):
        return "Die Videodatei fehlt oder wurde seit der Planung verändert."
    try:
        if entry.get("change_stamp") is not None and local_change_stamp(
            entry["source"], entry["receipt"],
        ) != entry["change_stamp"]:
            return "Die Videodatei wurde seit der Planung verändert oder ist in Verwendung."
    except OSError:
        return "Die geplante Videodatei ist nicht erreichbar."
    if any(not receipt_matches(path, proof) for path, proof in entry["companions"].items()):
        return "Eine Begleitdatei fehlt oder wurde seit der Planung verändert."
    anchors = entry.get("base_anchors", {})
    if target is not None and anchors:
        target_path = Path(target).resolve()
        if not any(target_path.is_relative_to(anchor["base"]) and same_object(anchor["path"], anchor["identity"])
                   for anchor in anchors.values()):
            return "Das Ziel liegt außerhalb erreichbarer gespeicherter Zielordner."
    if entry["target"]:
        if target is not None and path_compare_key(Path(target).resolve()) != path_compare_key(entry["target"]):
            return "Das ermittelte Ziel weicht vom gespeicherten Ziel ab."
        anchor = entry["anchor"]
        planned = Path(entry["target"])
        if not anchor:
            return "Der geplante Zielordner war beim Speichern nicht überprüfbar."
        if not same_object(anchor["path"], anchor["identity"]) or planned.resolve() != planned:
            return "Der gespeicherte Zielordner ist nicht erreichbar oder wurde ausgetauscht."
        destination = planned / Path(entry["source"]).name
        expected = entry.get("destination")
        if expected is not None:
            if not receipt_matches(destination, expected):
                return "Die Datei am geplanten Ziel wurde seit der Planung verändert."
        elif destination.exists() or destination.is_symlink():
            return "Der geplante Dateiname ist inzwischen belegt."
    return ""


def _entry_recovery_error(entry, bases, active_sources):
    if path_compare_key(entry["source"]) in active_sources:
        return "Ein Move-Journal übernimmt diese Datei."
    if entry["target"] and not is_planned_move_target_valid(
        entry["source"], entry["target"],
        tv_path=bases.get("tv"), anime_path=bases.get("anime"), filme_path=bases.get("film"),
    ):
        return "Das gespeicherte Ziel liegt außerhalb der geplanten Zielordner."
    if entry["target"] and entry.get("anchor") is None:
        # A disconnected share could not provide an identity when scheduled.
        # Once the recorded base is back, bind it before starting a new move.
        # The unknown destination snapshot still forbids a late collision.
        available = {key: value for key, value in _base_anchors(bases).items()
                     if Path(value["base"]).is_dir()}
        planned = Path(entry["target"]).resolve()
        if any(planned.is_relative_to(anchor["base"]) for anchor in available.values()):
            entry["anchor"] = _anchor(planned)
            entry.update(target=str(planned), plan={**entry["plan"], "target": str(planned)})
            entry["base_anchors"] = {**available, **entry["base_anchors"]}
    return scheduled_entry_error(entry)


def prepare_scheduled_resume(run, *, root=None):
    active_sources = {
        path_compare_key(source)
        for journal in read_active_move_journals(root)
        for source, row in journal.get("files", {}).items()
        if row.get("status") not in {"ok", "skipped"}
    }
    ready = {}
    blocked = {}
    for entry in run["files"].values():
        if not isinstance(entry, dict) or not isinstance(entry.get("source"), str):
            continue
        source = entry["source"]
        entry = dict(entry, base_anchors=run.get("base_anchors") or {})
        try:
            error = _entry_recovery_error(entry, run["target_paths"], active_sources)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            error = str(exc)
        if error:
            blocked[source] = error
        else:
            ready[source] = entry
    return ready, blocked


def resume_move_context(run, ready):
    return {
        "schedule_run_id": run["run_id"],
        "timing": run.get("timing"),
        "deadline": run.get("deadline"),
        "target_paths": run["target_paths"],
        "conflict_mode": run["conflict_mode"],
        "episode_replacement_mode": run["episode_replacement_mode"],
        "planned_targets": {
            source: {
                **entry["plan"], "scheduled_entry": {key: value for key, value in entry.items() if key != "plan"},
                "schedule_run_id": run["run_id"],
                "job_origin": {"run_id": run["run_id"], "input_path": entry["input_path"]},
            }
            for source, entry in ready.items()
        },
        "sidecar_outputs_by_video": {source: list(entry["companions"]) for source, entry in ready.items()},
    }
