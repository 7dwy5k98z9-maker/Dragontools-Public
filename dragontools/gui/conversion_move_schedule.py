"""Per-run selection and local wall-clock deadline for automatic moves."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from enum import Enum


class MoveTiming(str, Enum):
    EACH = "each"
    ALL = "all"
    AT_TIME = "at_time"


def next_move_time(now: datetime, selected_time: time) -> datetime:
    deadline = datetime.combine(now.date(), selected_time)
    if deadline < now.replace(second=0, microsecond=0):
        deadline += timedelta(days=1)
    return deadline


@dataclass
class ConversionMoveSchedule:
    timing: MoveTiming | None
    deadline: datetime | None = None
    attempted: set[str] = field(default_factory=set)
    conversion_finished: bool = False

    def due(self, now: datetime) -> bool:
        return self.deadline is None or now >= self.deadline

    def remaining(self, finished: set[str]) -> list[str]:
        return sorted(finished.difference(self.attempted))
