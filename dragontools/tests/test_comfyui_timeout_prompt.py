from __future__ import annotations

from types import SimpleNamespace

import pytest

from dragontools.core import comfyui_timeout_prompts as prompts
from dragontools.core.timeout_settings import get_default
from dragontools.worker import comfyui_job_monitor as monitor


@pytest.mark.parametrize("mode,decision,expected", [
    ("auto", None, "INACTIVITY_TIMEOUT"),
    ("ask", "abort", "INACTIVITY_TIMEOUT"),
    ("ask", "continue", "success"),
    ("ask", None, "success"),
    ("disabled", None, "success"),
    ("manual", None, "ABORTED"),
])
def test_timeout_monitor(tmp_path, monkeypatch, mode, decision, expected):
    clock = [0.0]
    seen = []
    cancelled = []
    worker = SimpleNamespace(abort_requested=False)
    original_request = prompts.request

    def request(*args):
        item = original_request(*args)
        seen.append((clock[0], item))
        return item

    def sleep(seconds):
        clock[0] += seconds
        if seen and clock[0] >= 45 and len(seen) == 1 and decision is not None:
            prompts.answer(seen[0][1], abort=decision == "abort")
        if mode == "manual" and clock[0] >= 45:
            worker.abort_requested = True

    def history(prompt_id):
        complete = clock[0] >= 90
        status = {"status_str": "success" if complete else "running", "completed": complete}
        return SimpleNamespace(success=True, payload={prompt_id: {"status": status}})

    def cancel(prompt_id):
        cancelled.append((prompt_id, clock[0]))
        return SimpleNamespace(success=True, message="")

    monkeypatch.setattr(monitor.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(monitor.time, "sleep", sleep)
    monkeypatch.setattr(prompts, "request", request)
    result = monitor.wait_for_completion(SimpleNamespace(history=history, cancel=cancel), "own-job",
        tmp_path / "manifest.json", "film.mkv", worker=worker, log=None,
        inactivity_timeout_s=None if mode == "disabled" else 30,
        timeout_action="auto" if mode == "auto" else "ask")
    assert ("success" if result.success else result.error) == expected
    assert not prompts.pending_requests()
    if mode == "auto":
        assert cancelled == [("own-job", 30.0)] and not seen
    elif mode == "ask" and decision == "abort":
        assert cancelled == [("own-job", 45.0)] and len(seen) == 1
    elif mode == "ask" and decision == "continue":
        assert not cancelled and [t for t, _ in seen] == [30.0, 75.0]
    elif mode == "ask":
        assert not cancelled and len(seen) == 1
    elif mode == "manual":
        assert cancelled == [("own-job", 45.0)] and len(seen) == 1
    else:
        assert not cancelled and not seen


def test_timeout_default_is_ten_hours():
    assert get_default("comfyui_inactivity_timeout_s") == 36_000


def test_distinct_requests_and_stale_answers():
    first = prompts.request("same", "a.mkv", "ComfyUI", 30)
    second = prompts.request("same", "a.mkv", "ComfyUI", 30)
    try:
        prompts.answer(first, abort=False)
        prompts.answer(first, abort=True)
        assert prompts.get_decision(first) == "continue"
        assert prompts.get_decision(second) is None
        prompts.dismiss(first)
        prompts.answer(first, abort=True)
        assert prompts.get_decision(first) is None
    finally:
        prompts.dismiss(first)
        prompts.dismiss(second)


def test_ffmpeg_repeated_stats_do_not_extend_timeout_and_progress_closes_prompt(monkeypatch):
    from dragontools.worker import tool_process_lifecycle as tools

    clock = [0.0]
    monkeypatch.setattr(tools.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(prompts, "interactive_timeout_available", lambda: True)
    lifecycle = tools.ProcessLifecycle(
        ["ffmpeg", "-progress", "pipe:1", "-i", "test.mkv"], "Bildzahlprüfung", 5,
        timeout_mode="inactivity", timeout_action="ask",
    )
    try:
        lifecycle.note_progress_line("frame=80")
        clock[0] = 4
        lifecycle.note_progress_line("frame=80")
        lifecycle.note_progress_line("progress=continue")
        assert lifecycle.last_activity == 0.0
        clock[0] = 5
        assert lifecycle.handle_timeout() is None
        prompt, = prompts.pending_requests()
        assert prompt.input_path == "test.mkv" and prompt.progress == "80 Bilder"
        clock[0] = 7
        lifecycle.note_progress_line("frame=81")
        assert lifecycle.handle_timeout() is None
        assert not prompts.pending_requests()
        assert not lifecycle.timed_out
    finally:
        lifecycle.finish(0)


def test_continue_then_abort_tools_uses_the_same_process(monkeypatch):
    from dragontools.worker import tool_process_lifecycle as tools

    clock = [0.0]
    stopped = []
    monkeypatch.setattr(tools.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(prompts, "interactive_timeout_available", lambda: True)
    lifecycle = tools.ProcessLifecycle(["mkvmerge"], "Mux", 10, timeout_action="ask")
    monkeypatch.setattr(lifecycle, "_terminate", lambda: stopped.append(True))
    try:
        clock[0] = 10
        assert lifecycle.handle_timeout() is None
        first, = prompts.pending_requests()
        assert first.kind == "absolute"
        prompts.answer(first, abort=False)
        assert lifecycle.handle_timeout() is None
        clock[0] = 19
        assert lifecycle.handle_timeout() is None
        assert not prompts.pending_requests()
        clock[0] = 20
        assert lifecycle.handle_timeout() is None
        second, = prompts.pending_requests()
        prompts.answer(second, abort=True)
        assert lifecycle.handle_timeout() == 124
        assert lifecycle.timed_out and stopped == [True]
    finally:
        lifecycle.finish(124)
