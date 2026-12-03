# -*- coding: utf-8 -*-
"""Low-level urllib error classification for metadata providers."""
from __future__ import annotations

import json
import math
from http.client import IncompleteRead, RemoteDisconnected
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .online_metadata_retry import RetryableOnlineMetadataError
from .renamer_lookup_scope import current_renamer_lookup
from .online_metadata_types import (
    OnlineMetadataAuthError,
    OnlineMetadataError,
    OnlineMetadataNotFoundError,
    OnlineMetadataResponseError,
)

_RETRYABLE_HTTP_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


def request_json(
    request: Request,
    timeout: float,
    *,
    label: str,
    auth_error_template: str | None = None,
) -> dict[str, Any]:
    """Open one JSON request and classify permanent vs. transient failures."""
    try:
        with urlopen(request, timeout=timeout) as response:
            try:
                payload = json.loads(_response_body(response).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise OnlineMetadataResponseError(
                    f"{label}-Antwort war kein gültiges UTF-8-JSON."
                ) from exc
            if not isinstance(payload, dict):
                raise OnlineMetadataResponseError(
                    f"{label}-Antwort hat ein unerwartetes JSON-Format "
                    f"({type(payload).__name__} statt Objekt)."
                )
            return payload
    except HTTPError as exc:
        if exc.code in (401, 403) and auth_error_template:
            raise OnlineMetadataAuthError(auth_error_template.format(code=exc.code)) from exc
        if current_renamer_lookup() is None:
            detail = _http_error_detail(exc)
        else:
            detail = ""
            exc.close()
        message = f"{label} meldet HTTP {exc.code}{detail}"
        if exc.code == 404:
            raise OnlineMetadataNotFoundError(message) from exc
        if exc.code in _RETRYABLE_HTTP_STATUS:
            raise RetryableOnlineMetadataError(
                message,
                retry_after=_retry_after_seconds(exc.headers.get("Retry-After") if exc.headers else None),
                http_status=exc.code,
            ) from exc
        raise OnlineMetadataError(message) from exc
    except URLError as exc:
        raise RetryableOnlineMetadataError(
            f"{label} ist nicht erreichbar: {exc.reason}"
        ) from exc
    except TimeoutError as exc:
        raise RetryableOnlineMetadataError(
            f"{label}-Abfrage hat zu lange gedauert."
        ) from exc
    except (IncompleteRead, RemoteDisconnected, ConnectionError) as exc:
        raise RetryableOnlineMetadataError(f'{label}-Verbindung wurde vor vollständiger Antwort beendet.') from exc


def _http_error_detail(exc: HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace")
    except Exception:
        return ""
    return f" ({body[:200]})" if body else ""


def _response_body(response) -> bytes:
    lookup = current_renamer_lookup()
    if lookup is None:
        return response.read()
    read_chunk = getattr(response, "read1", None)
    if read_chunk is None:
        body = response.read()
        lookup.checkpoint()
        return body

    body = bytearray()
    while True:
        lookup.checkpoint()
        chunk = read_chunk(64 * 1024)
        if not chunk:
            lookup.check_deadline()
            return bytes(body)
        body.extend(chunk)


def _retry_after_seconds(value: str | None) -> float | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None
