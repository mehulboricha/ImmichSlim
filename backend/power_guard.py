"""macOS sleep prevention (caffeinate) and battery guard for unattended runs."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from typing import Any


def get_battery_status() -> dict[str, Any]:
    """Read AC/battery state and percentage on macOS via pmset -g batt."""
    if platform.system() != "Darwin" or not shutil.which("pmset"):
        return {"supported": False, "on_battery": False, "percent": None}
    try:
        res = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3)
        out = res.stdout or ""
        on_battery = "Battery Power" in out
        m = re.search(r"(\d+)%", out)
        pct = int(m.group(1)) if m else None
        return {"supported": True, "on_battery": on_battery, "percent": pct}
    except Exception:
        return {"supported": False, "on_battery": False, "percent": None}


class PowerGuard:
    """Prevents macOS system sleep during active optimization batches using caffeinate."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self, prevent_sleep: bool = True) -> bool:
        if not prevent_sleep or platform.system() != "Darwin":
            return False
        caffeinate_bin = shutil.which("caffeinate")
        if not caffeinate_bin:
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True
        try:
            self._proc = subprocess.Popen(
                [caffeinate_bin, "-dimsu", "-w", str(os.getpid())],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception:
            self._proc = None
            return False

    def stop(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def is_low_battery(self, pause_on_low_battery: bool, min_battery_percent: int) -> tuple[bool, dict[str, Any]]:
        status = get_battery_status()
        if not pause_on_low_battery or not status["on_battery"] or status["percent"] is None:
            return False, status
        return status["percent"] < min_battery_percent, status

    def get_memory_pressure(self) -> str:
        """Return macOS memory pressure state: 'normal', 'warn', or 'critical'."""
        if platform.system() != "Darwin":
            return "normal"
        try:
            res = subprocess.run(
                ["memory_pressure", "-Q"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            out = (res.stdout or "").lower()
            if "critical" in out:
                return "critical"
            if "warn" in out:
                return "warn"
            return "normal"
        except Exception:
            return "normal"
