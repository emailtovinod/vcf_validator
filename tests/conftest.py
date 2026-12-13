"""Shared helpers: every test replays the bundled demo fixture; nothing connects anywhere."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from vks_validator.cli import _demo_config
from vks_validator.config import parse_config
from vks_validator.engine import RunResult, execute


def demo_run(
    mutate: Callable[[dict[str, Any]], None] | None = None,
    configure: Callable[[dict[str, Any]], None] | None = None,
    only: list[str] | None = None,
) -> RunResult:
    cfg, fixture = _demo_config()
    fixture = copy.deepcopy(fixture)
    if mutate:
        mutate(fixture)
    if configure:
        raw = cfg.model_dump(mode="json", exclude_none=True)
        configure(raw)
        cfg = parse_config(raw, "test config")
    return execute(cfg, "test-run", fixture, only)


def status_of(result: RunResult, check_id: str, target: str = "site") -> str:
    found = [r for r in result.results if r.id == check_id and r.target == target]
    assert found, f"no result for {check_id}@{target}"
    return str(found[0].status)


@pytest.fixture(scope="session")
def baseline() -> RunResult:
    return demo_run()
