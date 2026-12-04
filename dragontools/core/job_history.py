"""Join durable conversion, postprocess and transfer records for display/export."""
from __future__ import annotations

import csv
import json
import os
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from .job_journal_storage import job_journal_dir
from .json_io import atomic_write_json
from .move_journal_storage import move_journal_dir
from .path_syntax import path_compare_key
from .scheduled_moves import scheduled_move_runs


_CONVERSION_LABELS = {
    "ok": "Erfolgreich", "error": "Fehler", "skipped": "Übersprungen",
    "queued": "Wartend", "running": "In Bearbeitung", "warn": "Warnung",
}
_MOVE_LABELS = {
    "ok": "Verschoben", "error": "Fehler", "skipped": "Übersprungen",
    "warn": "Nacharbeit offen", "queued": "Wartend", "running": "Wird verschoben",
}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _duration(started, finished):
    try:
        seconds = (datetime.fromisoformat(finished) - datetime.fromisoformat(started)).total_seconds()
    except (ValueError, TypeError):
        return None
    return seconds if seconds >= 0 else None


def _read_runs(folder, journal_format):
    results = {}
    for path in (*folder.glob("*.json"), *(folder / "Abgeschlossen").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("format") != journal_format or not isinstance(data.get("files"), dict):
            continue
        run_id = str(data.get("run_id") or path.stem)
        stamp = str(data.get("updated_at") or data.get("started_at") or "")
        previous = results.get(run_id)
        if previous is None or stamp >= previous[0]:
            results[run_id] = (stamp, dict(data, run_id=run_id))
    return [run for _, run in sorted(results.values(), key=lambda item: item[0])]


def _conversion_rows(runs):
    for run in runs:
        for source, row in run["files"].items():
            if not isinstance(row, dict):
                continue
            yield (run["run_id"], path_compare_key(source)), {
                "run_id": run["run_id"], "mode": run.get("mode", ""), "codec": run.get("codec", ""),
                "input_path": source, "output_path": row.get("output_path", ""),
                "started_at": row.get("started_at") or run.get("started_at", ""),
                "finished_at": row.get("finished_at", ""), "conversion_status": row.get("status", ""),
                "message": row.get("message", ""), "log_file": run.get("log_file", ""),
                "report": _mapping(row.get("report")), "artifacts": _mapping(row.get("artifacts")),
                "file_override": _mapping(_mapping(run.get("file_overrides")).get(source)),
                "encoder_profile": _mapping(run.get("encoder_profile")),
                "moves": [],
            }


def _move_rows(runs):
    for run in runs:
        targets = {path_compare_key(path): entry for path, entry in _mapping(run.get("planned_targets")).items()}
        for source, row in run["files"].items():
            if not isinstance(row, dict):
                continue
            plan = targets.get(path_compare_key(source))
            origin = plan.get("job_origin") if isinstance(plan, dict) else None
            move = {
                "run_id": run["run_id"], "source": source, "destination": row.get("dest_path", ""),
                "status": row.get("status", ""), "phase": row.get("phase", ""),
                "started_at": row.get("started_at", ""), "finished_at": row.get("finished_at", ""),
                "elapsed_s": _duration(row.get("started_at"), row.get("finished_at")),
                "message": row.get("message", ""), "log_file": run.get("log_file", ""),
            }
            if isinstance(origin, dict) and origin.get("run_id") and origin.get("input_path"):
                key = (str(origin["run_id"]), path_compare_key(origin["input_path"]))
            else:
                key = (run["run_id"], path_compare_key(source))
            yield key, move


def load_job_history(root=None):
    rows = dict(_conversion_rows(_read_runs(job_journal_dir(root), "DragonToolsJobJournal")))
    for key, move in _move_rows(_read_runs(move_journal_dir(root), "DragonToolsMoveJournal")):
        row = rows.setdefault(key, {
            "run_id": key[0], "mode": "move", "input_path": move["source"],
            "started_at": move["started_at"], "moves": [],
        })
        row["moves"].append(move)
    for run in scheduled_move_runs(root):
        for entry in run["files"].values():
            key = (run["run_id"], path_compare_key(_mapping(entry).get("input_path") or ""))
            row = rows.get(key)
            if row:
                row["move_plan"] = {
                    "deadline": run.get("deadline"), "timing": run.get("timing"), "target": entry.get("target"),
                }
    return sorted(rows.values(), key=lambda row: row.get("started_at") or "", reverse=True)


def history_move_label(row):
    moves = row["moves"]
    if moves:
        status = moves[-1]["status"]
        return _MOVE_LABELS.get(status, status or "Offen")
    return "Geplant" if row.get("move_plan") else ""


def history_conversion_label(row):
    status = row.get("conversion_status", "")
    return _CONVERSION_LABELS.get(status, status)


def history_has_failed(row):
    return row.get("conversion_status") == "error" or (
        bool(row["moves"]) and row["moves"][-1].get("status") == "error"
    )


def history_has_open_postprocess(row):
    artifacts = row.get("artifacts") or {}
    return any(
        isinstance(item, dict) and item.get("status") in {"error", "warn", "queued", "running", "pending"}
        for item in artifacts.get("postprocess") or []
    ) or bool(row["moves"] and row["moves"][-1].get("status") == "warn")


def history_retry_plan(row):
    codec = row.get("codec")
    if (row.get("mode") != "convert" or row.get("conversion_status") != "error"
            or codec not in {"h265", "h264", "av1"} or row.get("output_path")):
        return None
    source = row["input_path"]
    override = deepcopy(row.get("file_override") or {})
    profile = row.get("encoder_profile") or {}
    if profile:
        assigned = _mapping(override.get("encoder_profile"))
        base_options = _mapping(profile.get("encoder_options"))
        assigned_options = _mapping(assigned.get("encoder_options"))
        if assigned_options.get("encoder", base_options.get("encoder")) != base_options.get("encoder"):
            base_options = {}
        override["encoder_profile"] = {
            **deepcopy(profile), **assigned, "encoder_options": {**base_options, **assigned_options},
        }
    return {"files": [source], "file_overrides": {source: override}, "codec": codec}


def _spreadsheet_value(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _csv_cells(row):
    report = row.get("report") or {}
    move = row["moves"][-1] if row["moves"] else {}
    plan = row.get("move_plan") or {}
    return tuple(map(_spreadsheet_value, (
        row["run_id"], row.get("started_at"), row["input_path"], row.get("output_path"),
        history_conversion_label(row), history_move_label(row), move.get("destination"),
        report.get("elapsed_s"), move.get("elapsed_s"), plan.get("deadline"),
        report.get("size_before"), (row.get("artifacts") or {}).get("output_size"),
        report.get("phases_s"), report.get("tools"),
        report.get("content_reads"), report.get("content_bytes"), report.get("packet_scans"),
        (row.get("artifacts") or {}).get("postprocess"), row.get("message"), move.get("message"),
    )))


def export_job_history(rows, destination):
    path = Path(destination)
    if path.suffix.casefold() == ".json":
        files = [{k: v for k, v in row.items() if k not in {"file_override", "encoder_profile"}} for row in rows]
        atomic_write_json(path, {"format": "DragonToolsJobHistory", "version": 1, "files": files})
        return
    temp = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8-sig", newline="", delete=False) as handle:
            temp = Path(handle.name)
            writer = csv.writer(handle, delimiter=";")
            writer.writerow((
                "Auftrag", "Start", "Eingabe", "Ausgabe", "Konvertierung", "Verschieben", "Ziel",
                "Konvertierung (s)", "Verschieben (s)", "Verschiebezeitpunkt",
                "Eingabe (Byte)", "Ausgabe (Byte)", "Phasen (s)", "Werkzeugstarts", "SHA-Lesungen", "SHA-Bytes",
                "Paket-SHA-Scans", "Nachbearbeitung", "Hinweis Konvertierung", "Hinweis Verschieben",
            ))
            writer.writerows(map(_csv_cells, rows))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
