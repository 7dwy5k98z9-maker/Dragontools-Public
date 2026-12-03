"""Bounded retries for transient Windows rename and replace failures."""
import time
from collections.abc import Callable


_TRANSIENT_WINDOWS_ERRORS = {5, 32, 33}
_RETRY_DELAYS = (0.01, 0.025, 0.05, 0.10)


def retry_windows_file_operation(
    operation: Callable[[], None], *, before_retry: Callable[[], None] | None = None,
) -> None:
    for attempt in range(len(_RETRY_DELAYS) + 1):
        try:
            operation()
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in _TRANSIENT_WINDOWS_ERRORS or attempt == len(_RETRY_DELAYS):
                raise
            time.sleep(_RETRY_DELAYS[attempt])
            if before_retry is not None:
                before_retry()
