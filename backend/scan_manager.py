"""Background scan manager so Internal and External library scans continue across tab switches and page reloads."""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import (
    ConversionProfile,
    RootConfig,
    compute_action_settings_signature,
    resolve_conversion_age_days,
)
from backend.database import Database
from backend.external_source import scan_external_candidates
from backend.immich_client import ImmichClient, classify_internal_candidates


def apply_live_overrides(
    prof: ConversionProfile,
    live_age_mode: str | None = None,
    live_custom_days: int | None = None,
) -> ConversionProfile:
    """Return a copy of prof with optional Live Photo age overrides applied."""
    out = copy.deepcopy(prof)
    if live_age_mode in ("same_as_global", "immediate", "custom_days"):
        out.live_photo.age_mode = live_age_mode  # type: ignore[assignment]
    if live_custom_days is not None:
        out.live_photo.custom_age_days = live_custom_days
    return out


@dataclass
class ScanState:
    """Live state & cached results for a background Internal or External scan."""

    mode: str
    status: str = "idle"  # idle | running | completed | cancelled | failed
    scan_id: str = ""
    started_at: str = ""
    finished_at: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    total_targets: int = 0
    completed_targets: int = 0
    current_target: str = ""
    current_instance_id: str = ""
    current_instance_name: str = ""
    message: str = ""
    candidates: list[dict[str, Any]] = field(default_factory=list)
    count: int = 0
    total_bytes: int = 0
    live_mov_reclaimable_bytes: int = 0
    live_verified_count: int = 0
    live_warning_count: int = 0
    duplicate_count: int = 0
    skipped_history_count: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)

    def recompute_totals(self) -> None:
        self.count = len(self.candidates)
        self.total_bytes = sum(int(c.get("size_bytes", 0)) for c in self.candidates)
        if self.mode == "internal":
            self.live_mov_reclaimable_bytes = sum(
                int(c.get("live_photo_video_size", 0))
                for c in self.candidates
                if c.get("eligible_live_strip")
            )
        else:
            self.live_verified_count = sum(1 for c in self.candidates if c.get("live_verified"))
            self.live_warning_count = sum(1 for c in self.candidates if c.get("safety_warning"))
            self.duplicate_count = sum(1 for c in self.candidates if c.get("duplicate_output_exists"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "status": self.status,
            "running": self.status == "running",
            "scan_id": self.scan_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "params": self.params,
            "total_targets": self.total_targets,
            "completed_targets": self.completed_targets,
            "current_target": self.current_target,
            "current_instance_id": self.current_instance_id,
            "current_instance_name": self.current_instance_name,
            "message": self.message,
            "candidates": self.candidates,
            "count": self.count,
            "total_bytes": self.total_bytes,
            "live_mov_reclaimable_bytes": self.live_mov_reclaimable_bytes,
            "live_verified_count": self.live_verified_count,
            "live_warning_count": self.live_warning_count,
            "duplicate_count": self.duplicate_count,
            "skipped_history_count": self.skipped_history_count,
            "errors": self.errors,
        }


class ScanManager:
    """Coordinates long-running Internal & External scans asynchronously on the backend."""

    def __init__(
        self,
        emit_cb: Callable[[dict[str, Any]], Coroutine[Any, Any, None]] | None = None,
        db: Database | None = None,
    ) -> None:
        self._emit_cb = emit_cb
        self.db = db
        self.states: dict[str, ScanState] = {
            "internal": ScanState(mode="internal"),
            "external": ScanState(mode="external"),
        }
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def _filter_resolved_candidates(
        self,
        state: ScanState,
        candidates: list[dict[str, Any]],
        mode: str,
        prof: ConversionProfile,
        min_savings_percent: float,
        include_previously_skipped: bool,
    ) -> list[dict[str, Any]]:
        if not self.db or not candidates:
            return candidates
        by_id, by_path = self.db.load_resolved_index(mode)

        def _check(cand: dict[str, Any], action_type: str) -> tuple[str | None, str]:
            sig = compute_action_settings_signature(action_type, prof, min_savings_percent)
            rows: list[dict[str, str]] = []
            if mode == "internal" and cand.get("id"):
                rows = by_id.get((cand["id"], action_type), [])
            if not rows and cand.get("original_path"):
                ush = cand.get("user_name") or cand.get("source_name") or ""
                rows = by_path.get((ush, cand["original_path"], action_type), [])
            for r in rows:
                if r["status"] == "success":
                    return "success", "Already optimized in a previous run"
            for r in rows:
                if r["status"] == "skipped" and Database._skip_row_matches_settings(
                    r["profile_id"],
                    r["settings_sig"],
                    r["error_log"],
                    prof.id,
                    sig,
                    min_savings_percent,
                ):
                    return "skipped", r["error_log"] or "Previously skipped with same settings"
            return None, ""

        kept: list[dict[str, Any]] = []
        for c in candidates:
            actions: list[str] = []
            if c.get("eligible_live_strip"):
                actions.append(
                    "android_motion_strip" if c.get("is_android_motion_photo") else "live_photo_strip"
                )
            if c.get("eligible_convert"):
                actions.append("video_convert" if c.get("media_type") == "video" else "photo_convert")
            if not actions:
                kept.append(c)
                continue

            results = [_check(c, act) for act in actions]
            if all(st == "success" for st, _ in results):
                state.skipped_history_count += 1
                continue
            if all(st in ("success", "skipped") for st, _ in results):
                skip_reason = next((msg for st, msg in results if st == "skipped" and msg), "Previously skipped")
                if not include_previously_skipped:
                    state.skipped_history_count += 1
                    continue
                c["previously_skipped"] = True
                c["skip_reason"] = skip_reason
            kept.append(c)
        return kept

    def set_emit_callback(
        self, emit_cb: Callable[[dict[str, Any]], Coroutine[Any, Any, None]]
    ) -> None:
        self._emit_cb = emit_cb

    def get_all_states(self) -> dict[str, Any]:
        return {
            "internal": self.states["internal"].to_dict(),
            "external": self.states["external"].to_dict(),
        }

    async def _emit(self) -> None:
        if self._emit_cb:
            await self._emit_cb({"type": "scan_state", "data": self.get_all_states()})

    async def _execute_internal(
        self,
        state: ScanState,
        cfg: RootConfig,
        *,
        instance_id: str = "all",
        user_id: str = "all",
        media_filter: str = "all",
        global_age_days: int | None = None,
        live_age_mode: str | None = None,
        live_custom_days: int | None = None,
        profile_id: str | None = None,
        include_previously_skipped: bool = False,
        emit_progress: bool = True,
    ) -> ScanState:
        use_inst_prof = not profile_id or profile_id == "__instance__"
        explicit_prof = (
            None
            if use_inst_prof
            else apply_live_overrides(cfg.get_profile(profile_id), live_age_mode, live_custom_days)
        )
        targets = [
            (inst, u)
            for inst, u in cfg.iter_immich_users()
            if (instance_id == "all" or inst.id == instance_id)
            and (user_id == "all" or u.id == user_id)
        ]
        state.total_targets = len(targets)
        state.completed_targets = 0
        state.message = (
            f"Scanning {len(targets)} enabled Immich user(s)..."
            if targets
            else "No enabled Immich users matched filters"
        )
        if emit_progress:
            await self._emit()

        for idx, (inst, u) in enumerate(targets, start=1):
            state.current_target = f"{inst.name} · {u.name}"
            state.current_instance_id = inst.id
            state.current_instance_name = inst.name
            state.message = f"Scanning {state.current_target} ({idx}/{len(targets)})..."
            if emit_progress:
                await self._emit()
            prof = explicit_prof or apply_live_overrides(
                inst.get_effective_profile(cfg), live_age_mode, live_custom_days
            )
            age_days = resolve_conversion_age_days(cfg.performance.global_age_days, prof, global_age_days)
            try:
                client = ImmichClient(u.server_url, u.api_key)
                raw_assets = await client.search_internal_assets()
                cands = classify_internal_candidates(
                    raw_assets, u, age_days, prof, media_filter=media_filter
                )
                cands = self._filter_resolved_candidates(
                    state,
                    cands,
                    "internal",
                    prof,
                    cfg.performance.min_savings_percent,
                    include_previously_skipped,
                )
                state.candidates.extend(cands)
                state.recompute_totals()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.errors.append({"user": state.current_target, "error": str(exc)})
            state.completed_targets = idx
            if emit_progress:
                await self._emit()

        state.current_target = ""
        state.current_instance_id = ""
        state.current_instance_name = ""
        state.status = "completed"
        state.finished_at = datetime.now(timezone.utc).isoformat()
        hidden_note = (
            f" ({state.skipped_history_count} previously optimized/skipped hidden)"
            if state.skipped_history_count > 0
            else ""
        )
        state.message = f"Completed: {state.count} eligible assets across {len(targets)} user(s){hidden_note}"
        if emit_progress:
            await self._emit()
        return state

    async def _execute_external(
        self,
        state: ScanState,
        cfg: RootConfig,
        temp_dir: Path,
        *,
        source_id: str = "all",
        media_filter: str = "all",
        global_age_days: int | None = None,
        live_age_mode: str | None = None,
        live_custom_days: int | None = None,
        profile_id: str | None = None,
        include_previously_skipped: bool = False,
        emit_progress: bool = True,
    ) -> ScanState:
        use_inst_prof = not profile_id or profile_id == "__instance__"
        explicit_prof = (
            None
            if use_inst_prof
            else apply_live_overrides(cfg.get_profile(profile_id), live_age_mode, live_custom_days)
        )
        targets = [
            src
            for src in cfg.external_sources
            if src.enabled and (source_id == "all" or src.id == source_id)
        ]
        state.total_targets = len(targets)
        state.completed_targets = 0
        state.message = (
            f"Scanning {len(targets)} enabled external source(s)..."
            if targets
            else "No enabled external sources matched filters"
        )
        if emit_progress:
            await self._emit()

        loop = asyncio.get_running_loop()
        for idx, src in enumerate(targets, start=1):
            linked_inst = cfg.get_instance(src.immich_instance_id) if src.immich_instance_id else None
            state.current_target = src.name
            state.current_instance_id = linked_inst.id if linked_inst else src.id
            state.current_instance_name = linked_inst.name if linked_inst else src.name
            state.message = f"Scanning {src.name} ({idx}/{len(targets)})..."
            if emit_progress:
                await self._emit()
            base_prof = src.get_effective_profile(cfg)
            prof = explicit_prof or apply_live_overrides(base_prof, live_age_mode, live_custom_days)
            age_days = resolve_conversion_age_days(cfg.performance.global_age_days, prof, global_age_days)
            try:
                cands = await loop.run_in_executor(
                    None,
                    lambda s=src, a=age_days, p=prof: scan_external_candidates(
                        s,
                        global_age_days=a,
                        profile=p,
                        temp_dir=temp_dir,
                        media_filter=media_filter,
                        db=self.db,
                    ),
                )
                cands = self._filter_resolved_candidates(
                    state,
                    cands,
                    "external",
                    prof,
                    cfg.performance.min_savings_percent,
                    include_previously_skipped,
                )
                state.candidates.extend(cands)
                state.recompute_totals()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.errors.append({"source": src.name, "error": str(exc)})
            state.completed_targets = idx
            if emit_progress:
                await self._emit()

        state.current_target = ""
        state.current_instance_id = ""
        state.current_instance_name = ""
        state.status = "completed"
        state.finished_at = datetime.now(timezone.utc).isoformat()
        hidden_note = (
            f" ({state.skipped_history_count} previously optimized/skipped hidden)"
            if state.skipped_history_count > 0
            else ""
        )
        state.message = f"Completed: {state.count} eligible items across {len(targets)} source(s){hidden_note}"
        if emit_progress:
            await self._emit()
        return state

    async def start_internal(self, cfg: RootConfig, **kwargs: Any) -> tuple[bool, ScanState]:
        existing_task = self._tasks.get("internal")
        if existing_task and not existing_task.done():
            return False, self.states["internal"]

        state = ScanState(
            mode="internal",
            status="running",
            scan_id=f"scan-{uuid.uuid4().hex[:8]}",
            started_at=datetime.now(timezone.utc).isoformat(),
            params={k: v for k, v in kwargs.items() if v is not None},
            message="Starting background internal scan...",
        )
        self.states["internal"] = state
        await self._emit()

        async def _runner() -> None:
            try:
                await self._execute_internal(state, cfg, **kwargs)
            except asyncio.CancelledError:
                state.status = "cancelled"
                state.finished_at = datetime.now(timezone.utc).isoformat()
                state.current_target = ""
                state.message = f"Scan cancelled ({state.count} items found before stop)"
                await self._emit()
            except Exception as exc:
                state.status = "failed"
                state.finished_at = datetime.now(timezone.utc).isoformat()
                state.current_target = ""
                state.errors.append({"user": "Scan", "error": str(exc)})
                state.message = f"Scan failed: {exc}"
                await self._emit()

        self._tasks["internal"] = asyncio.create_task(_runner())
        return True, state

    async def start_external(
        self, cfg: RootConfig, temp_dir: Path, **kwargs: Any
    ) -> tuple[bool, ScanState]:
        existing_task = self._tasks.get("external")
        if existing_task and not existing_task.done():
            return False, self.states["external"]

        state = ScanState(
            mode="external",
            status="running",
            scan_id=f"scan-{uuid.uuid4().hex[:8]}",
            started_at=datetime.now(timezone.utc).isoformat(),
            params={k: v for k, v in kwargs.items() if v is not None},
            message="Starting background external scan...",
        )
        self.states["external"] = state
        await self._emit()

        async def _runner() -> None:
            try:
                await self._execute_external(state, cfg, temp_dir, **kwargs)
            except asyncio.CancelledError:
                state.status = "cancelled"
                state.finished_at = datetime.now(timezone.utc).isoformat()
                state.current_target = ""
                state.message = f"Scan cancelled ({state.count} items found before stop)"
                await self._emit()
            except Exception as exc:
                state.status = "failed"
                state.finished_at = datetime.now(timezone.utc).isoformat()
                state.current_target = ""
                state.errors.append({"source": "Scan", "error": str(exc)})
                state.message = f"Scan failed: {exc}"
                await self._emit()

        self._tasks["external"] = asyncio.create_task(_runner())
        return True, state

    async def cancel(self, mode: str) -> bool:
        task = self._tasks.get(mode)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            return True
        return False

    async def run_internal_sync(self, cfg: RootConfig, **kwargs: Any) -> dict[str, Any]:
        state = ScanState(
            mode="internal",
            status="running",
            scan_id=f"scan-{uuid.uuid4().hex[:8]}",
            started_at=datetime.now(timezone.utc).isoformat(),
            params={k: v for k, v in kwargs.items() if v is not None},
        )
        self.states["internal"] = state
        await self._execute_internal(state, cfg, emit_progress=False, **kwargs)
        await self._emit()
        return state.to_dict()

    async def run_external_sync(self, cfg: RootConfig, temp_dir: Path, **kwargs: Any) -> dict[str, Any]:
        state = ScanState(
            mode="external",
            status="running",
            scan_id=f"scan-{uuid.uuid4().hex[:8]}",
            started_at=datetime.now(timezone.utc).isoformat(),
            params={k: v for k, v in kwargs.items() if v is not None},
        )
        self.states["external"] = state
        await self._execute_external(state, cfg, temp_dir, emit_progress=False, **kwargs)
        await self._emit()
        return state.to_dict()

    async def shutdown(self) -> None:
        for mode in list(self._tasks.keys()):
            await self.cancel(mode)
