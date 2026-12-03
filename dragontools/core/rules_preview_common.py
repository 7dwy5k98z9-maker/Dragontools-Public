from __future__ import annotations

from typing import Any


def preview_uses_strip_only(preview: dict[str, Any]) -> bool:
    """Read the effective mode, including older previews that only carry overrides."""
    overrides = preview.get("overrides") or {}
    return bool(preview.get("strip_only", overrides.get("processing_mode") == "strip_only"))


def lang(value: Any) -> str:
    text = str(value).strip().lower() if value is not None else ""
    return text or "und"


def enum_value(value: Any) -> Any:
    return getattr(value, "value", value)
