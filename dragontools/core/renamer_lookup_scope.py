"""Network budget and request reuse for one Renamer proposal."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from concurrent.futures import Executor, wait
from dataclasses import dataclass, field
from time import monotonic

from .online_metadata_types import OnlineMetadataError


_active_lookup = ContextVar("renamer_lookup", default=None)
PROPOSAL_BUDGET_S = 12.0
PROVIDER_REQUEST_TIMEOUT_S = 5.0


class RenamerLookupInterrupted(RuntimeError):
    """The request was superseded, paused for priority work, or cancelled."""


class RenamerLookupTimeLimit(OnlineMetadataError):
    """The current proposal has no time for another provider request."""


@dataclass
class RenamerLookup:
    executor: Executor
    cooldowns: dict[str, float]
    should_pause: Callable[[], bool]
    wait_for_pause: Callable[[float], bool]
    budget_s: float | None = None
    limited: bool = field(init=False, default=False)
    unavailable_providers: set[str] = field(init=False, default_factory=set)
    _responses: dict = field(init=False, repr=False, default_factory=dict)
    _failures: dict = field(init=False, repr=False, default_factory=dict)
    _deadline: float = field(init=False)

    def __post_init__(self):
        self._deadline = monotonic() + (PROPOSAL_BUDGET_S if self.budget_s is None else self.budget_s)

    def retry_scope(self) -> RenamerLookup:
        return RenamerLookup(self.executor, self.cooldowns, self.should_pause, self.wait_for_pause, budget_s=6.0)

    @contextmanager
    def activate(self):
        token = _active_lookup.set(self)
        try:
            yield
        finally:
            _active_lookup.reset(token)

    def _time_left(self) -> float:
        if self.should_pause():
            raise RenamerLookupInterrupted()
        return self.check_deadline()

    def check_deadline(self) -> float:
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            self._raise_time_limit()
        return remaining

    def _raise_time_limit(self) -> None:
        self.limited = True
        raise RenamerLookupTimeLimit("Zeitbudget für diese Metadatensuche erreicht.")

    def timeout(self, default: float) -> float:
        return min(default, PROVIDER_REQUEST_TIMEOUT_S, self._time_left())

    def before_attempt(self, provider: str) -> None:
        self.checkpoint()
        if self.cooldowns.get(self._provider_key(provider), 0.0) > monotonic():
            raise OnlineMetadataError(f"{provider} pausiert nach einem Provider-Wartehinweis.")

    def checkpoint(self) -> None:
        self._time_left()

    def defer_provider(self, provider: str, delay: float) -> None:
        self.cooldowns[self._provider_key(provider)] = monotonic() + delay

    @staticmethod
    def _provider_key(provider: str) -> str:
        return provider.removesuffix("-Login")

    def retry_wait(self, delay: float) -> None:
        if delay >= self._time_left():
            self._raise_time_limit()
        if self.wait_for_pause(delay):
            raise RenamerLookupInterrupted()

    def request_once(self, provider: str, request_key, operation):
        if request_key is None:
            return operation()
        key = (provider, request_key)
        if key in self._responses:
            return self._responses[key]
        if key in self._failures:
            raise self._failures[key]
        try:
            response = operation()
        except OnlineMetadataError as exc:
            self._failures[key] = exc
            raise
        self._responses[key] = response
        return response

    def query_providers(self, clients, callback):
        # A proposal uses at most one network job per configured provider.
        futures = [self.executor.submit(copy_context().run, callback, client) for client in clients]
        wait(futures)
        return [future.result() for future in futures]


def current_renamer_lookup() -> RenamerLookup | None:
    return _active_lookup.get()


def renamer_request_timeout(default: float) -> float:
    lookup = current_renamer_lookup()
    return lookup.timeout(default) if lookup is not None else default
