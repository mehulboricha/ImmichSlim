"""Tests for Smart Server Load Guard parsing, classification, and pause/resume logic."""

import asyncio

import pytest

from backend.config import LoadGuardConfig
from backend.load_guard import LoadGuard, LoadReading, classify_load, parse_loadavg_text


def test_parse_loadavg_formats() -> None:
    assert parse_loadavg_text("1.42 1.10 0.95 2/314 12345") == (1.42, 1.10, 0.95)
    assert parse_loadavg_text("7.85") == (7.85, None, None)
    assert parse_loadavg_text('{"load_1m": 8.4, "load_5m": 6.1}') == (8.4, 6.1, None)


def test_classify_load_thresholds() -> None:
    assert classify_load(2.1, 8.0) == "green"
    assert classify_load(5.0, 8.0) == "amber"
    assert classify_load(7.99, 8.0) == "amber"
    assert classify_load(8.0, 8.0) == "red"
    assert classify_load(12.5, 8.0) == "red"


@pytest.mark.asyncio
async def test_load_guard_pauses_above_threshold_and_resumes_below(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = LoadGuard()
    readings = iter(
        [
            LoadReading(load_1m=8.5, status="red", paused=True),
            LoadReading(load_1m=8.0, status="red", paused=True),
            LoadReading(load_1m=7.4, status="amber", paused=False),
        ]
    )
    events: list[bool] = []

    async def fake_probe(_cfg: LoadGuardConfig) -> LoadReading:
        return next(readings)

    async def fast_sleep(_sec: float) -> None:
        return None

    guard.probe = fake_probe  # type: ignore[method-assign]
    monkeypatch.setattr(asyncio, "sleep", fast_sleep)

    async def on_change(paused: bool, _reading: LoadReading) -> None:
        events.append(paused)

    cfg = LoadGuardConfig(enabled=True, max_load_threshold=8.0, poll_interval_sec=2)
    final = await asyncio.wait_for(guard.wait_if_overloaded(cfg, on_state_change=on_change), timeout=2.0)
    assert final.load_1m == 7.4
    assert events == [True, False]
