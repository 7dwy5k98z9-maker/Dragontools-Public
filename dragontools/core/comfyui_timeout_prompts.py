"""Thread-safe, Qt-independent mailbox for tool and ComfyUI timeout decisions."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Lock, current_thread, main_thread
from weakref import WeakSet


@dataclass(frozen=True, eq=False, slots=True)
class TimeoutPrompt:
    prompt_id: str
    input_path: str
    backend_label: str
    idle_seconds: float
    kind: str = "inactivity"
    progress: str = ""


_lock = Lock()
_requests: dict[TimeoutPrompt, str | None] = {}
_presenters: WeakSet = WeakSet()


def register_presenter(presenter) -> None:
    with _lock:
        _presenters.add(presenter)


def interactive_timeout_available() -> bool:
    # A synchronous operation on the GUI thread cannot display its own question.
    with _lock:
        return current_thread() is not main_thread() and bool(_presenters)


def request(prompt_id: str, input_path: str, backend_label: str, idle_seconds: float,
            kind: str = "inactivity", progress: str = "") -> TimeoutPrompt:
    item = TimeoutPrompt(prompt_id, input_path, backend_label, idle_seconds, kind, progress)
    with _lock:
        _requests[item] = None
    return item


def pending_requests() -> tuple[TimeoutPrompt, ...]:
    with _lock:
        return tuple(item for item, decision in _requests.items() if decision is None)


def answer(item: TimeoutPrompt, *, abort: bool) -> None:
    with _lock:
        if item in _requests and _requests[item] is None:
            _requests[item] = "abort" if abort else "continue"


def get_decision(item: TimeoutPrompt) -> str | None:
    with _lock:
        return _requests.get(item)


def dismiss(item: TimeoutPrompt) -> None:
    with _lock:
        _requests.pop(item, None)
