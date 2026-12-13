"""Replay of recorded responses. Used by ``demo``, ``run --fixture`` and the unit tests."""

from __future__ import annotations

from typing import Any

from ..errors import NotFound
from ..model import JSON
from .base import as_items


class FixtureSource:
    def __init__(self, name: str, data: dict[str, Any]) -> None:
        self.name = name
        self._data = data
        self.base_url = str(data.get("server-url", f"https://{name.replace('/', '-')}.fixture.invalid"))

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if path not in self._data:
            raise NotFound(f"{self.name}: no recorded response for {path}.", "Add it to the fixture file.")
        return self._data[path]

    def items(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]:
        return as_items(self.get(path, params))

    def text(self, path: str) -> str:
        return str(self.get(path))

    def anonymous_status(self, path: str) -> int:
        return int(self._data.get(f"anonymous:{path}", 401))

    def can_i(self, verb: str, resource: str, group: str = "") -> bool:
        return bool(self._data.get(f"can-i:{verb}:{resource}", False))

    def close(self) -> None:
        return None
