"""Inject a failure or late conflict immediately before the native publish."""

from dragontools.core import move_transaction


def before_staged_publish(monkeypatch, callback):
    publish = move_transaction._publish_staged_on_platform

    def intercepted(stage, destination, stage_stat):
        callback(str(stage), str(destination))
        return publish(stage, destination, stage_stat)

    monkeypatch.setattr(move_transaction, "_publish_staged_on_platform", intercepted)
