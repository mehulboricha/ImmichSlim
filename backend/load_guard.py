"""Smart Server Load Guard for protecting low-power Immich hosts (e.g., Raspberry Pi 4)."""

from __future__ import annotations

import asyncio
import json
import os
import platform
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from backend.config import LoadGuardConfig


def get_local_host_load() -> dict[str, Any]:
    """Return local Mac/host 1m/5m/15m load average and CPU core count."""
    label = "Mac Load" if platform.system() == "Darwin" else "Host Load"
    cores = os.cpu_count() or 1
    try:
        l1, l5, l15 = os.getloadavg()
        ratio = l1 / max(1, cores)
        status = "red" if ratio >= 1.5 else ("amber" if ratio >= 0.85 else "green")
        return {
            "label": label,
            "load_1m": round(l1, 2),
            "load_5m": round(l5, 2),
            "load_15m": round(l15, 2),
            "cpu_count": cores,
            "status": status,
        }
    except Exception:
        return {
            "label": label,
            "load_1m": None,
            "load_5m": None,
            "load_15m": None,
            "cpu_count": cores,
            "status": "unknown",
        }


@dataclass
class LoadReading:
    load_1m: float | None = None
    load_5m: float | None = None
    load_15m: float | None = None
    status: str = "unknown"  # green | amber | red | disabled | error | unknown
    paused: bool = False
    method: str = "http"
    error: str = ""
    checked_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "load_1m": self.load_1m,
            "load_5m": self.load_5m,
            "load_15m": self.load_15m,
            "status": self.status,
            "paused": self.paused,
            "method": self.method,
            "error": self.error,
            "checked_at": self.checked_at,
        }


def parse_loadavg_text(raw: str) -> tuple[float, float | None, float | None]:
    """Parse /proc/loadavg, a single float, or a JSON payload into (1m, 5m, 15m)."""
    text = raw.strip()
    if not text:
        raise ValueError("Empty load response")

    if text.startswith("{"):
        data = json.loads(text)
        for key in ("load_1m", "load1m", "load", "1m", "value"):
            if key in data:
                l1 = float(data[key])
                l5 = float(data["load_5m"]) if "load_5m" in data and data["load_5m"] is not None else None
                l15 = float(data["load_15m"]) if "load_15m" in data and data["load_15m"] is not None else None
                return l1, l5, l15
        raise ValueError(f"Unsupported JSON load keys: {list(data.keys())}")

    parts = text.split()
    l1 = float(parts[0])
    l5 = float(parts[1]) if len(parts) >= 2 else None
    l15 = float(parts[2]) if len(parts) >= 3 else None
    return l1, l5, l15


def classify_load(load_1m: float, threshold: float) -> str:
    if load_1m >= threshold:
        return "red"
    if load_1m >= 5.0:
        return "amber"
    return "green"


class LoadGuard:
    """Monitors remote Immich host CPU load via HTTP or SSH and throttles workers."""

    def __init__(self, db: Any | None = None) -> None:
        self.db = db
        self.latest = LoadReading()
        self.instance_readings: dict[str, dict[str, Any]] = {}
        self._is_paused_by_load = False

    async def _run_probe(self, cfg: LoadGuardConfig, record_db: bool = True) -> LoadReading:
        now = datetime.now(timezone.utc).isoformat()
        if not cfg.enabled:
            return LoadReading(status="disabled", paused=False, method=cfg.method, checked_at=now)

        try:
            if cfg.method == "http":
                l1, l5, l15 = await self._probe_http(cfg)
            else:
                l1, l5, l15 = await self._probe_ssh(cfg)

            status = classify_load(l1, cfg.max_load_threshold)
            paused = l1 >= cfg.max_load_threshold
            reading = LoadReading(
                load_1m=round(l1, 2),
                load_5m=round(l5, 2) if l5 is not None else None,
                load_15m=round(l15, 2) if l15 is not None else None,
                status=status,
                paused=paused,
                method=cfg.method,
                checked_at=now,
            )
            if record_db and self.db is not None:
                self.db.record_load_sample(l1, l5, l15, paused)
            return reading
        except Exception as exc:
            err_msg = str(exc).strip() or type(exc).__name__
            return LoadReading(
                status="error",
                paused=False,
                method=cfg.method,
                error=err_msg,
                checked_at=now,
            )

    async def probe(self, cfg: LoadGuardConfig, record_db: bool = True) -> LoadReading:
        reading = await self._run_probe(cfg, record_db=record_db)
        self.latest = reading
        self._is_paused_by_load = reading.paused
        return reading

    async def probe_instance(
        self,
        instance_id: str,
        instance_name: str,
        cfg: LoadGuardConfig,
        update_primary: bool = False,
        record_db: bool = True,
    ) -> LoadReading:
        reading = await self._run_probe(cfg, record_db=record_db)
        self.instance_readings[instance_id] = {
            "instance_id": instance_id,
            "instance_name": instance_name,
            "reading": reading.to_dict(),
            "threshold": cfg.max_load_threshold,
            "enabled": cfg.enabled,
        }
        if update_primary:
            self.latest = reading
            self._is_paused_by_load = reading.paused
        return reading

    async def _probe_http(self, cfg: LoadGuardConfig) -> tuple[float, float | None, float | None]:
        if not cfg.http_url or "YOUR_SERVER_IP" in cfg.http_url:
            raise ValueError("Load Guard HTTP URL is not configured")
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(cfg.http_url)
            resp.raise_for_status()
            return parse_loadavg_text(resp.text)

    async def _probe_ssh(self, cfg: LoadGuardConfig) -> tuple[float, float | None, float | None]:
        if not cfg.ssh_host:
            raise ValueError("Load Guard SSH host is not configured")
        import asyncssh  # lazy import

        connect_kwargs: dict[str, Any] = {
            "host": cfg.ssh_host,
            "port": cfg.ssh_port,
            "username": cfg.ssh_user or None,
            "known_hosts": None,
        }
        key_path = os.path.expanduser(cfg.ssh_key_path) if cfg.ssh_key_path else ""
        if key_path and os.path.exists(key_path):
            connect_kwargs["client_keys"] = [key_path]
        if cfg.ssh_password:
            connect_kwargs["password"] = cfg.ssh_password

        async with asyncssh.connect(**connect_kwargs) as conn:
            result = await conn.run("cat /proc/loadavg 2>/dev/null || cut -d ' ' -f1 /proc/loadavg", check=True)
            return parse_loadavg_text(result.stdout)

    async def wait_if_overloaded(
        self,
        cfg: LoadGuardConfig,
        stop_event: asyncio.Event | None = None,
        on_state_change: Callable[[bool, LoadReading], Awaitable[None]] | None = None,
        immich_queue_fn: Callable[[], Awaitable[int]] | None = None,
    ) -> LoadReading:
        """Block until server 1m load drops strictly below threshold (and optional Immich queue < cap)."""
        if not cfg.enabled:
            return LoadReading(status="disabled", paused=False, method=cfg.method)

        was_paused = False
        while True:
            if stop_event is not None and stop_event.is_set():
                return self.latest

            reading = await self.probe(cfg)
            queue_overloaded = False
            if cfg.check_immich_jobs and immich_queue_fn is not None:
                try:
                    q_count = await immich_queue_fn()
                    if q_count >= cfg.max_immich_queued_jobs:
                        queue_overloaded = True
                        reading.paused = True
                        reading.status = "red"
                        reading.error = f"Immich job queue: {q_count} >= {cfg.max_immich_queued_jobs}"
                except Exception:
                    pass

            # If probe errored (e.g. unconfigured endpoint), do not deadlock forever unless queue/load exceeded
            if (reading.status == "error" or reading.load_1m is None) and not queue_overloaded:
                if was_paused and on_state_change:
                    await on_state_change(False, reading)
                return reading

            load_ok = reading.load_1m is None or reading.load_1m < cfg.max_load_threshold
            if load_ok and not queue_overloaded:
                if was_paused and on_state_change:
                    await on_state_change(False, reading)
                return reading

            if not was_paused:
                was_paused = True
                if on_state_change:
                    await on_state_change(True, reading)

            # Wait poll interval, waking early if stop_event fires
            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=cfg.poll_interval_sec)
                    return reading
                except asyncio.TimeoutError:
                    continue
            else:
                await asyncio.sleep(cfg.poll_interval_sec)
