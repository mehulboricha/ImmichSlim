"""Self-contained ./.temp scratch folder manager with strict lifecycle cleanup."""

from __future__ import annotations

import atexit
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend.config import DEFAULT_TEMP_DIR, PROJECT_ROOT


def _format_bytes(num: int) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0:
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.2f} PB"


def _sanitize_key(key: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", key).strip("._-")
    return cleaned[:80] or "asset"


class TempManager:
    """Manages the project-local ./.temp directory with automatic lifecycle cleanup."""

    def __init__(self, temp_dir: Path | str | None = None) -> None:
        raw = Path(temp_dir) if temp_dir else DEFAULT_TEMP_DIR
        if not raw.is_absolute():
            raw = (PROJECT_ROOT / raw).resolve()
        self.temp_dir = raw
        self._atexit_registered = False

    def ensure_dir(self) -> Path:
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        return self.temp_dir

    def register_atexit(self) -> None:
        if not self._atexit_registered:
            atexit.register(self.shutdown_wipe)
            self._atexit_registered = True

    def wipe(self) -> int:
        """Remove all files and subdirectories inside ./.temp, keeping the folder itself."""
        removed_bytes = 0
        if self.temp_dir.exists():
            for entry in list(self.temp_dir.iterdir()):
                try:
                    if entry.is_dir() and not entry.is_symlink():
                        for f in entry.rglob("*"):
                            if f.is_file():
                                removed_bytes += f.stat().st_size
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        if entry.is_file():
                            removed_bytes += entry.stat().st_size
                        entry.unlink(missing_ok=True)
                except OSError:
                    pass
        self.ensure_dir()
        return removed_bytes

    def startup_sweep(self) -> int:
        """Sweep and empty ./.temp on server startup or at the start of a batch run."""
        self.register_atexit()
        return self.wipe()

    def shutdown_wipe(self) -> int:
        """Wipe ./.temp on process completion, stop, or shutdown."""
        return self.wipe()

    def create_asset_dir(self, asset_key: str) -> Path:
        """Create an isolated scratch directory for one asset inside ./.temp."""
        self.ensure_dir()
        safe = _sanitize_key(asset_key)
        target = self.temp_dir / safe
        counter = 1
        while target.exists():
            target = self.temp_dir / f"{safe}_{counter}"
            counter += 1
        target.mkdir(parents=True, exist_ok=True)
        return target

    def cleanup_asset_dir(self, asset_dir: Path | None) -> None:
        """Immediately delete one asset's scratch directory from ./.temp."""
        if asset_dir is None:
            return
        try:
            resolved = asset_dir.resolve()
            root_resolved = self.temp_dir.resolve()
            if resolved != root_resolved and root_resolved in resolved.parents:
                shutil.rmtree(resolved, ignore_errors=True)
        except OSError:
            pass

    @contextmanager
    def asset_scope(self, asset_key: str) -> Iterator[Path]:
        """Context manager ensuring per-asset temp cleanup on success, skip, or error."""
        work_dir = self.create_asset_dir(asset_key)
        try:
            yield work_dir
        finally:
            self.cleanup_asset_dir(work_dir)

    def get_free_bytes(self) -> int:
        """Return free disk bytes available on the ./.temp filesystem."""
        self.ensure_dir()
        try:
            return int(shutil.disk_usage(self.temp_dir).free)
        except OSError:
            return 0

    def has_sufficient_disk_space(
        self,
        orig_size_bytes: int = 0,
        min_free_gb: float = 2.0,
    ) -> tuple[bool, int, int]:
        """Check if ./.temp has at least max(orig_size * 2.5, min_free_gb * 1GB) free."""
        free = self.get_free_bytes()
        required = max(int(orig_size_bytes * 2.5), int(min_free_gb * (1024**3)))
        return free >= required, free, required

    def get_stats(self) -> dict[str, Any]:
        """Return live disk usage metrics for ./.temp."""
        self.ensure_dir()
        total_bytes = 0
        file_count = 0
        dir_count = 0
        for item in self.temp_dir.rglob("*"):
            try:
                if item.is_file():
                    total_bytes += item.stat().st_size
                    file_count += 1
                elif item.is_dir():
                    dir_count += 1
            except OSError:
                continue
        return {
            "temp_dir": str(self.temp_dir),
            "bytes_used": total_bytes,
            "human_size": _format_bytes(total_bytes),
            "file_count": file_count,
            "dir_count": dir_count,
            "free_bytes": self.get_free_bytes(),
        }
