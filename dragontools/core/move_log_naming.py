"""Names for move summaries and per-file logs."""
from datetime import datetime
from itertools import count
from pathlib import Path
import re

from .path_syntax import user_path_name

_early_moves = count(1)


def early_move_log_context() -> dict:
    return {"early_number": next(_early_moves)}


def move_log_stamp(now: datetime) -> str:
    return now.strftime("%d.%m.%Y %H-%M-%S_%f")


def move_log_paths(directory: Path, context: dict, now: datetime):
    stamp = move_log_stamp(now)
    if number := context.get("early_number"):
        label = f"{number} Vorzeitiges verschieben"
    elif context.get("timing") == "at_time" and context.get("deadline"):
        time = datetime.fromisoformat(context["deadline"]).strftime("%H-%M")
        label = f"Verschiebebefehl_({time})"
    else:
        label = "Verschieben"
    folder = directory
    if context.get("timing") == "each" and not context.get("early_number"):
        folder /= "Verschieben " + (context.get("stamp") or stamp)
    return folder, folder / f"{label} {stamp}.txt", folder / f"Complet Log {stamp}.txt"


def per_file_move_log(directory: Path, path: str, now: datetime) -> Path:
    stem = Path(user_path_name(path)).stem
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).rstrip(" .")[:140] or "Datei"
    title = f"{stem} {now:%d.%m.%y}"
    result = directory / f"{title}.txt"
    if result.exists():
        result = directory / f"{title} {now:%H-%M-%S_%f}.txt"
    return result
