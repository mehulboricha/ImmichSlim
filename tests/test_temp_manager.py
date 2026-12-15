"""Tests for self-contained ./.temp lifecycle cleanup."""

from pathlib import Path

import pytest

from backend.temp_manager import TempManager


def test_temp_startup_sweep_and_shutdown_wipe(tmp_path: Path) -> None:
    temp_dir = tmp_path / ".temp"
    temp_dir.mkdir()
    stale_dir = temp_dir / "stale_asset"
    stale_dir.mkdir()
    (stale_dir / "orphan.mov").write_bytes(b"1234567890")
    (temp_dir / "leftover.tmp").write_bytes(b"abc")

    mgr = TempManager(temp_dir)
    removed = mgr.startup_sweep()
    assert removed == 13
    assert temp_dir.exists()
    assert list(temp_dir.iterdir()) == []

    # Create files then shutdown wipe
    with mgr.asset_scope("job1") as work:
        (work / "in.jpg").write_bytes(b"hello")
        stats = mgr.get_stats()
        assert stats["bytes_used"] == 5
        assert stats["file_count"] == 1

    # asset_scope should already have cleaned up per-asset dir
    assert mgr.get_stats()["bytes_used"] == 0

    (temp_dir / "extra.bin").write_bytes(b"xyz")
    mgr.shutdown_wipe()
    assert mgr.get_stats()["bytes_used"] == 0


def test_asset_scope_cleans_on_exception(tmp_path: Path) -> None:
    mgr = TempManager(tmp_path / ".temp")
    with pytest.raises(RuntimeError):
        with mgr.asset_scope("failing_asset") as work:
            (work / "partial.mp4").write_bytes(b"corrupt")
            raise RuntimeError("boom")

    assert mgr.get_stats()["file_count"] == 0
    assert mgr.get_stats()["dir_count"] == 0
