from types import SimpleNamespace

import pytest

from dragontools.gui.watch_folder_controller import WatchFolderController
from dragontools.gui.convert_widget_watch_intake import ConvertWidgetWatchMixin
from dragontools.gui.conversion_worker_lifecycle import ConversionWorkerLifecycle


@pytest.mark.parametrize('thread_stops', [False, True])
def test_stop_blocks_already_queued_scan_and_candidates(thread_stops):
    calls = []
    owner = SimpleNamespace(
        _stopped=False, _timer=SimpleNamespace(stop=lambda: calls.append('timer')),
        _thread=SimpleNamespace(isRunning=lambda: True, requestInterruption=lambda: calls.append('interrupt'),
                                wait=lambda _: thread_stops),
        _status=lambda _: None, _persist_state=lambda: calls.append('persist'),
    )
    assert WatchFolderController.stop(owner, timeout_ms=0) == thread_stops
    assert owner._stopped
    # Must return before touching scanner, settings or dispatch, even if wait timed out.
    WatchFolderController._start_scan(owner)
    WatchFolderController._handle_candidates(owner, [object()])
    WatchFolderController.refresh_settings(owner)
    assert calls[:2] == ['timer', 'interrupt']


@pytest.mark.parametrize('aborted,shutdown', [(True, False), (False, True), (True, True)])
def test_intake_and_delayed_autostart_are_blocked(aborted, shutdown):
    class Converter(ConvertWidgetWatchMixin):
        pass
    owner = Converter()
    owner._state = SimpleNamespace(watch_intake_blocked=aborted)
    owner.shut_cb = SimpleNamespace(isChecked=lambda: shutdown)
    owner._watch_auto_start_eligible = {'queued'}
    assert owner.enqueue_watch_folder_files(['new.mkv']) == []
    owner._watch_maybe_auto_start()
    assert not owner._watch_auto_start_eligible


@pytest.mark.parametrize("blocked_by", ["preflight", "move", "profile"])
def test_blocked_duplicate_scan_keeps_the_existing_completion_owner(blocked_by):
    from logging import getLogger
    from dragontools.core.path_syntax import path_compare_key
    from dragontools.gui.watch_folder_intake import dispatch_watch_candidates
    from dragontools.gui.watch_folder_main_window_bridge import enqueue_watch_folder_files

    class Converter(ConvertWidgetWatchMixin):
        def _is_queue_blocking_move_active(self):
            return blocked_by == "move"

        def _watch_profile_override(self, _key):
            return {}

        def _log(self, *_):
            pass

    path = r"C:\Watch\queued.mkv"
    key = path_compare_key(path)
    item = object()
    converter = Converter()
    converter._state = SimpleNamespace(watch_intake_blocked=blocked_by == "preflight")
    converter._watch_owned_items = {key: (path, item)}
    converter.file_list = SimpleNamespace(item_for_path=lambda name: item if name == path else None)
    queued = SimpleNamespace(path=path, codec="h265", profile_key="named", auto_start=True)
    new = SimpleNamespace(path=r"C:\Watch\new.mkv", codec="h265", profile_key="named", auto_start=True)
    pending = {}
    completed = []

    def enqueue_first(*, completion_callback, **_):
        converter._watch_completion_callbacks = {key: completion_callback}
        return [path]

    def complete(*result):
        completed.append(result)
        pending.pop(key)

    dispatch_watch_candidates([queued], pending=pending, enqueue=enqueue_first,
                              complete=complete, manual=False, log=getLogger(__name__))
    window = SimpleNamespace(_tab_widgets={"h265": converter})
    dispatch_watch_candidates([queued, new], pending=pending, enqueue=lambda **kw: enqueue_watch_folder_files(window, **kw),
                              complete=complete, manual=False, log=getLogger(__name__))
    assert pending == {key: queued}
    converter._watch_on_file_result(path, "finished.mkv", "✅")
    assert completed == [(path, True, "finished.mkv")]
    assert pending == {}


def test_abort_latches_watch_gate_even_without_current_worker():
    owner = SimpleNamespace(
        _state=SimpleNamespace(),
        _ui=SimpleNamespace(abort_combo=SimpleNamespace(currentIndex=lambda: 0)),
        active_worker=lambda: None,
    )
    ConversionWorkerLifecycle.abort(owner)
    assert owner._state.watch_intake_blocked


def test_close_stops_intake_before_attempting_worker_shutdown(monkeypatch):
    import dragontools.gui.main_window_shutdown as module
    calls = []
    def stop_watch(_window, *, timeout_ms):
        assert timeout_ms == 0
        calls.append('watch')
        return True
    monkeypatch.setattr(module, 'stop_watch_folder_controller', stop_watch)
    monkeypatch.setattr(module, 'shutdown_loaded_widgets',
                        lambda *_args, **_kwargs: calls.append('workers') or SimpleNamespace(ok=False, still_running=['encoder']))
    monkeypatch.setattr(module, '_confirm_force_quit', lambda *_: False)
    assert not module.prepare_main_window_close(SimpleNamespace(_tab_widgets={}))
    assert calls == ['watch', 'workers']
