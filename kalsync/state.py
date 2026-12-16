from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .model import Block, Interval


class State:
    """Pamätá si, ktoré bloky kalsync zapísal do ktorého kalendára. Bez detailov stretnutí."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.blocks: dict[str, list[Block]] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for target, items in raw.get("blocks", {}).items():
                self.blocks[target] = [
                    Block(Interval.from_key(i["key"]), i["uid"], int(i.get("sequence", 0))) for i in items
                ]

    def get(self, target: str) -> list[Block]:
        return list(self.blocks.get(target, []))

    def set(self, target: str, blocks: list[Block]) -> None:
        self.blocks[target] = sorted(blocks, key=lambda b: b.interval)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "blocks": {
                t: [{"key": b.interval.key, "uid": b.uid, "sequence": b.sequence} for b in bl]
                for t, bl in self.blocks.items()
            },
        }
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.path)
