from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, order=True)
class Interval:
    """Obsadený čas v UTC. Nenesie žiadne detaily stretnutia."""

    start: datetime
    end: datetime

    @property
    def key(self) -> str:
        return f"{self.start.strftime('%Y%m%dT%H%M%SZ')}/{self.end.strftime('%Y%m%dT%H%M%SZ')}"

    @classmethod
    def from_key(cls, key: str) -> "Interval":
        from datetime import timezone
        a, b = key.split("/")
        fmt = "%Y%m%dT%H%M%SZ"
        return cls(
            datetime.strptime(a, fmt).replace(tzinfo=timezone.utc),
            datetime.strptime(b, fmt).replace(tzinfo=timezone.utc),
        )


@dataclass
class Block:
    """Blok, ktorý kalsync zapísal do cieľového kalendára."""

    interval: Interval
    uid: str
    sequence: int = 0


@dataclass
class Plan:
    target: str
    create: list[Block] = field(default_factory=list)
    cancel: list[Block] = field(default_factory=list)
    keep: list[Block] = field(default_factory=list)
