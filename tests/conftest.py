"""Shared pytest fixtures for ImmichSlim."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg_path = tmp_path / "data" / "config.yaml"
    monkeypatch.setenv("IMMICHSLIM_CONFIG", str(cfg_path))
    return tmp_path
