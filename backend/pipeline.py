"""Multi-worker async pipeline orchestrator for Internal & External modes."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import (
    ConversionProfile,
    ExternalSourceConfig,
    ImmichInstanceConfig,
    ImmichUserConfig,
    LoadGuardConfig,
    RootConfig,
    build_output_filename,
    compute_action_settings_signature,
    resolve_admin_immich_credentials,
)
from backend.database import Database
from backend.external_source import get_storage_backend
from backend.immich_client import ImmichClient
from backend.load_guard import LoadGuard, LoadReading, get_local_host_load
from backend.media_engine import (
    convert_photo,
    convert_video,
    detect_hdr_gain_map_photo,
    get_exiftool,
    probe_media,
    should_skip_bitrate_pre_download,
    should_skip_video_smart,
    summarize_metadata,
    verify_converted_media,
)
from backend.motion_photo import detect_android_motion_photo, strip_android_motion_photo
from backend.power_guard import PowerGuard
from backend.temp_manager import TempManager

STAGES = [
    "Load Check",
    "Download",
    "Probe",
    "Encode / Strip Live MOV",
    "Metadata",
    "Verify",
    "Upload/Write",
    "Safe Trash",
    "Temp Cleanup",
]


@dataclass
class WorkerState:
    worker_id: str
    asset_name: str = ""
    media_type: str = ""
    stage: str = "Idle"
    progress_pct: float = 0.0
    fps: float = 0.0
    status: str = "idle"  # idle | working | paused_load | paused_user | done
    instance_id: str = ""
    instance_name: str = ""
    load_threshold: float = 8.0
    outcome: str = ""  # success | skipped | failed
    reason: str = ""
    bytes_saved: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "asset_name": self.asset_name,
            "media_type": self.media_type,
            "stage": self.stage,
            "progress_pct": round(self.progress_pct, 1),
            "fps": round(self.fps, 1),
            "status": self.status,
            "instance_id": self.instance_id,
            "instance_name": self.instance_name,
            "load_threshold": self.load_threshold,
            "outcome": self.outcome,
            "reason": self.reason,
            "bytes_saved": self.bytes_saved,
        }


@dataclass
class PipelineState:
    running: bool = False
    paused_by_user: bool = False
    paused_by_load: bool = False
    job_id: str = ""
    mode: str = ""
    profile_id: str = ""
    dry_run: bool = True
    total: int = 0
    processed: int = 0
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    bytes_saved: int = 0
    workers: dict[str, WorkerState] = field(default_factory=dict)
    outcomes: list[dict[str, Any]] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "paused_by_user": self.paused_by_user,
            "paused_by_load": self.paused_by_load,
            "job_id": self.job_id,
            "mode": self.mode,
            "profile_id": self.profile_id,
            "dry_run": self.dry_run,
            "total": self.total,
            "processed": self.processed,
            "succeeded": self.succeeded,
            "skipped": self.skipped,
            "failed": self.failed,
            "bytes_saved": self.bytes_saved,
            "workers": [w.to_dict() for w in self.workers.values()],
            "outcomes": self.outcomes[-500:],
            "report": self.report,
        }


def _fmt_bytes_human(num_bytes: int) -> str:
    val = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{int(num_bytes)} B"


def build_webhook_request(
    webhook_url: str,
    event_data: dict[str, Any],
) -> tuple[dict[str, Any] | None, bytes | None, dict[str, str]]:
    """Build target-friendly webhook body & headers for Home Assistant, Discord, Slack, or ntfy."""
    status = str(event_data.get("status", "completed"))
    mode = str(event_data.get("mode", "internal"))
    dry_run = bool(event_data.get("dry_run", False))
    succeeded = int(event_data.get("succeeded", 0))
    skipped = int(event_data.get("skipped", 0))
    failed = int(event_data.get("failed", 0))
    bytes_saved = int(event_data.get("bytes_saved", 0))
    saved_human = _fmt_bytes_human(bytes_saved)
    error = str(event_data.get("error", "") or "")
    is_test = status == "test"

    title = (
        "ImmichSlim Test Notification"
        if is_test
        else f"ImmichSlim {'Dry-Run ' if dry_run else ''}Batch {status.title()} ({mode})"
    )
    summary = (
        "Webhook connectivity verified! ImmichSlim is ready to send batch digests."
        if is_test
        else f"{succeeded} succeeded · {skipped} skipped · {failed} failed · Saved {saved_human}"
        + (f" · Error: {error}" if error else "")
    )
    url_lower = webhook_url.lower()

    if "discord.com/api/webhooks" in url_lower or "discordapp.com/api/webhooks" in url_lower:
        color = 0xEF4444 if status == "failed" else (0x6366F1 if is_test else 0x10B981)
        return (
            {
                "content": f"**{title}** — {summary}",
                "embeds": [
                    {
                        "title": title,
                        "description": summary,
                        "color": color,
                        "fields": [
                            {"name": "Mode", "value": mode, "inline": True},
                            {"name": "Succeeded", "value": str(succeeded), "inline": True},
                            {"name": "Skipped", "value": str(skipped), "inline": True},
                            {"name": "Failed", "value": str(failed), "inline": True},
                            {"name": "Space Saved", "value": saved_human, "inline": True},
                        ],
                    }
                ],
            },
            None,
            {},
        )

    if "hooks.slack.com/" in url_lower:
        return ({"text": f"*{title}*\n{summary}"}, None, {})

    if "ntfy.sh/" in url_lower or "/ntfy/" in url_lower:
        tags = "white_check_mark" if status != "failed" else "warning"
        return (None, summary.encode("utf-8"), {"Title": title, "Tags": tags})

    payload = {
        "event": f"immichslim_job_{status}",
        "title": title,
        "summary": summary,
        "message": summary,
        "job_id": event_data.get("job_id", ""),
        "mode": mode,
        "profile_id": event_data.get("profile_id", ""),
        "dry_run": dry_run,
        "succeeded": succeeded,
        "skipped": skipped,
        "failed": failed,
        "bytes_saved": bytes_saved,
        "saved_human": saved_human,
        "error": error,
    }
    return (payload, None, {})


async def send_webhook_notification(
    webhook_url: str,
    event_data: dict[str, Any],
    *,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    url = webhook_url.strip()
    if not url:
        if raise_on_error:
            raise ValueError("Webhook URL is required")
        return {"ok": False, "detail": "No webhook URL configured"}
    json_body, raw_bytes, headers = build_webhook_request(url, event_data)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if json_body is not None:
                resp = await client.post(url, json=json_body, headers=headers)
            else:
                resp = await client.post(url, content=raw_bytes or b"", headers=headers)
            resp.raise_for_status()
            return {"ok": True, "status_code": resp.status_code, "detail": f"Delivered (HTTP {resp.status_code})"}
    except Exception as exc:
        if raise_on_error:
            raise RuntimeError(f"Webhook delivery failed: {exc}") from exc
        return {"ok": False, "detail": str(exc)}


    # PipelineManager starts below
class PipelineManager:
    """Coordinates background optimization batches, WebSocket events, and pause/stop controls."""

    def __init__(self, db: Database, temp_mgr: TempManager, load_guard: LoadGuard) -> None:
        self.db = db
        self.temp_mgr = temp_mgr
        self.load_guard = load_guard
        self.power_guard = PowerGuard()
        self.state = PipelineState()
        self.logs: deque[dict[str, Any]] = deque(maxlen=400)
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._stop_event = asyncio.Event()
        self._resume_event = asyncio.Event()
        self._resume_event.set()
        self._current_task: asyncio.Task[None] | None = None

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    async def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = json.dumps({"type": event_type, "data": payload})
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass

    async def log(self, level: str, message: str) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": level,
            "message": message,
        }
        self.logs.append(entry)
        await self._broadcast("log", entry)

    async def emit_state(self) -> None:
        data = self.state.to_dict()
        data["temp"] = self.temp_mgr.get_stats()
        data["load"] = self.load_guard.latest.to_dict()
        data["mac_load"] = get_local_host_load()
        data["memory_pressure"] = self.power_guard.get_memory_pressure()
        data["instance_loads"] = list(self.load_guard.instance_readings.values())
        await self._broadcast("state", data)

    def pause(self) -> None:
        self.state.paused_by_user = True
        self._resume_event.clear()

    def resume(self) -> None:
        self.state.paused_by_user = False
        self._resume_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()

    def _mark_worker_outcome(
        self,
        worker: WorkerState,
        *,
        status: str,
        filename: str,
        action_type: str,
        original_path: str,
        new_path: str = "",
        original_size: int = 0,
        new_size: int = 0,
        bytes_saved: int = 0,
        reason: str = "",
        user_or_share: str = "",
        codec: str = "",
        encoding_fps: float = 0.0,
    ) -> None:
        worker.outcome = status
        worker.reason = reason
        worker.bytes_saved = bytes_saved
        if status in ("success", "skipped"):
            worker.progress_pct = 100.0
        self.state.outcomes.append(
            {
                "filename": filename or Path(original_path).name,
                "original_path": original_path,
                "new_path": new_path,
                "action_type": action_type,
                "user_or_share": user_or_share,
                "original_size": original_size,
                "new_size": new_size,
                "bytes_saved": bytes_saved,
                "status": status,
                "reason": reason,
                "codec": codec,
                "encoding_fps": encoding_fps,
            }
        )

    async def _wait_if_paused(self, worker: WorkerState) -> bool:
        """Wait for manual pause or Server Load Guard. Returns False if stopped."""
        if self._stop_event.is_set():
            return False
        if self.state.paused_by_user:
            worker.status = "paused_user"
            worker.stage = "Paused by User"
            await self.emit_state()
            await self._resume_event.wait()
        return not self._stop_event.is_set()

    async def start_batch(
        self,
        cfg: RootConfig,
        mode: str,
        items: list[dict[str, Any]],
        profile: ConversionProfile,
        dry_run: bool,
        strip_live_only: bool = False,
        trigger_external_scan: bool = False,
        source_name: str = "",
        use_instance_profiles: bool = False,
    ) -> str:
        if self.state.running:
            raise RuntimeError("A processing job is already running")

        self._stop_event.clear()
        self._resume_event.set()
        self.temp_mgr.startup_sweep()

        job_id = self.db.create_job(
            mode=mode,
            source_name=source_name or mode,
            profile_id="__instance__" if use_instance_profiles else profile.id,
            dry_run=dry_run,
            total_items=len(items),
        )
        try:
            self.db.update_job(
                job_id,
                pending_items_json=json.dumps(
                    {
                        "mode": mode,
                        "source_name": source_name or mode,
                        "profile_id": "__instance__" if use_instance_profiles else profile.id,
                        "dry_run": dry_run,
                        "strip_live_only": strip_live_only,
                        "trigger_external_scan": trigger_external_scan,
                        "use_instance_profiles": use_instance_profiles,
                        "items": items,
                    }
                ),
            )
        except Exception:
            pass
        self.state = PipelineState(
            running=True,
            job_id=job_id,
            mode=mode,
            profile_id="__instance__" if use_instance_profiles else profile.id,
            dry_run=dry_run,
            total=len(items),
        )
        await self.log(
            "info",
            f"Started {mode} batch ({len(items)} items) | profile={'Instance Profiles' if use_instance_profiles else profile.name} | dry_run={dry_run} | strip_live_only={strip_live_only}",
        )
        await self.emit_state()

        self._current_task = asyncio.create_task(
            self._run_batch(
                cfg,
                mode,
                items,
                profile,
                dry_run,
                strip_live_only,
                trigger_external_scan,
                job_id,
                use_instance_profiles=use_instance_profiles,
            )
        )
        return job_id

    async def resume_interrupted_job(self, cfg: RootConfig, job_id: str) -> str:
        """Resume a previously interrupted batch job, skipping already-completed items."""
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError(f"Job '{job_id}' not found")
        if job.get("status") != "interrupted":
            raise ValueError(f"Job '{job_id}' is not in interrupted state (status={job.get('status')})")
        raw_pending = job.get("pending_items_json") or "[]"
        payload = json.loads(raw_pending)
        if not isinstance(payload, dict) or not payload.get("items"):
            raise ValueError(f"Job '{job_id}' has no saved pending items to resume")
        mode = str(payload.get("mode") or job["mode"])
        use_inst = bool(payload.get("use_instance_profiles", False))
        prof_id = str(payload.get("profile_id") or job.get("profile_id") or "immichslim_default")
        prof = cfg.get_profile("immichslim_default" if prof_id == "__instance__" else prof_id)
        self.db.update_job(job_id, status="resumed")
        return await self.start_batch(
            cfg=cfg,
            mode=mode,
            items=list(payload["items"]),
            profile=prof,
            dry_run=bool(payload.get("dry_run", False)),
            strip_live_only=bool(payload.get("strip_live_only", False)),
            trigger_external_scan=bool(payload.get("trigger_external_scan", True)),
            source_name=f"Resume {job_id}",
            use_instance_profiles=use_inst,
        )

    async def _run_batch(
        self,
        cfg: RootConfig,
        mode: str,
        items: list[dict[str, Any]],
        profile: ConversionProfile,
        dry_run: bool,
        strip_live_only: bool,
        trigger_external_scan: bool,
        job_id: str,
        use_instance_profiles: bool = False,
    ) -> None:
        photo_sem = asyncio.Semaphore(cfg.performance.photo_workers)
        video_sem = asyncio.Semaphore(cfg.performance.video_workers)
        video_mem_lock = asyncio.Lock()
        users_by_id = {u.id: (inst, u) for inst, u in cfg.iter_immich_users(include_disabled=True)}
        ext_by_id = {e.id: e for e in cfg.external_sources}
        touched_ext_sources: set[str] = set()

        if not dry_run:
            if self.power_guard.start(cfg.performance.prevent_mac_sleep):
                await self.log("info", "macOS caffeinate active — preventing system sleep during batch")

        async def _immich_queue_count(
            inst: ImmichInstanceConfig | None = None,
            ext_cfg: ExternalSourceConfig | None = None,
        ) -> int:
            creds = resolve_admin_immich_credentials(cfg, instance=inst, external_source=ext_cfg)
            if not creds:
                return 0
            url, key, _label = creds
            return await ImmichClient(url, key).get_queued_job_count()

        paused_scopes: set[str] = set()

        def _make_load_cb(threshold: float, label: str = ""):
            prefix = f"[{label}] " if label else ""
            scope_key = label or "__default__"

            async def _cb(is_paused: bool, reading: LoadReading) -> None:
                if is_paused:
                    paused_scopes.add(scope_key)
                else:
                    paused_scopes.discard(scope_key)
                self.state.paused_by_load = bool(paused_scopes)
                if is_paused:
                    reason = reading.error or f"{reading.load_1m} >= {threshold}"
                    await self.log("warn", f"{prefix}Paused — Waiting for Server Load ({reason})")
                else:
                    await self.log(
                        "info",
                        f"{prefix}Server Load recovered ({reading.load_1m} < {threshold}) — resuming workers",
                    )
                await self.emit_state()

            return _cb

        async def _process_one(idx: int, item: dict[str, Any]) -> None:
            if self._stop_event.is_set():
                return

            wid = f"w-{(idx % max(1, cfg.performance.photo_workers + cfg.performance.video_workers)) + 1}"
            worker = WorkerState(
                worker_id=wid,
                asset_name=item.get("filename", item.get("original_path", "item")),
                media_type=item.get("media_type", "photo"),
                stage="Load Check",
                status="working",
            )
            self.state.workers[wid] = worker

            is_video_work = item.get("media_type") == "video" and not item.get("eligible_live_strip")
            sem = video_sem if is_video_work else photo_sem
            async with sem:
                if not await self._wait_if_paused(worker):
                    return

                # macOS memory pressure guard for video encodes
                mem_pressure = self.power_guard.get_memory_pressure() if (is_video_work and not dry_run) else "normal"
                while mem_pressure == "critical" and not self._stop_event.is_set():
                    worker.status = "paused_user"
                    worker.stage = "Paused — High Memory Pressure"
                    await self.emit_state()
                    await asyncio.sleep(5)
                    mem_pressure = self.power_guard.get_memory_pressure()

                # ./.temp free disk space pre-flight guard
                while not dry_run and not self._stop_event.is_set():
                    ok_disk, free_b, req_b = self.temp_mgr.has_sufficient_disk_space(
                        int(item.get("size_bytes") or 0),
                        cfg.performance.min_temp_free_gb,
                    )
                    if ok_disk:
                        break
                    worker.status = "paused_user"
                    worker.stage = f"Paused — Low Local Disk Space ({_fmt_bytes_human(free_b)} free < {_fmt_bytes_human(req_b)})"
                    await self.emit_state()
                    await asyncio.sleep(10)

                # Optional macOS low-battery safety pause
                while not dry_run:
                    low_bat, bat_info = self.power_guard.is_low_battery(
                        cfg.performance.pause_on_low_battery, cfg.performance.min_battery_percent
                    )
                    if not low_bat or self._stop_event.is_set():
                        break
                    worker.status = "paused_user"
                    worker.stage = f"Paused — Low Battery ({bat_info.get('percent')}%)"
                    await self.emit_state()
                    await asyncio.sleep(15)

                worker.status = "working"
                acquired_mem_lock = False
                if is_video_work and mem_pressure == "warn":
                    await video_mem_lock.acquire()
                    acquired_mem_lock = True

                eff_profile = cfg.resolve_item_profile(
                    mode, item, profile, use_instance_profiles=use_instance_profiles
                )
                # Resume check (skip items already completed or previously skipped under same settings)
                if item.get("eligible_live_strip") and (eff_profile.live_photo.policy == "strip" or strip_live_only):
                    action_type = "android_motion_strip" if item.get("is_android_motion_photo") else "live_photo_strip"
                else:
                    action_type = "video_convert" if item.get("media_type") == "video" else "photo_convert"
                settings_sig = compute_action_settings_signature(
                    action_type, eff_profile, cfg.performance.min_savings_percent
                )
                prior_res = (
                    None
                    if dry_run
                    else self.db.get_prior_resolution(
                        mode=mode,
                        original_id=item.get("id", "") if mode == "internal" else "",
                        original_path=item.get("original_path", ""),
                        action_type=action_type,
                        user_or_share=item.get("user_name") or item.get("source_name") or "",
                        profile_id=eff_profile.id,
                        settings_sig=settings_sig,
                        min_savings_percent=cfg.performance.min_savings_percent,
                        include_skipped=not bool(item.get("previously_skipped")),
                    )
                )
                if prior_res:
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=worker.asset_name,
                        action_type=action_type,
                        original_path=item.get("original_path", ""),
                        original_size=int(item.get("size_bytes", 0)),
                        reason=prior_res["reason"],
                        user_or_share=item.get("user_name") or item.get("source_name") or "",
                    )
                    await self.log("info", f"Resume skip ({prior_res['reason']}): {worker.asset_name}")
                    await self.emit_state()
                    return

                try:
                    if mode == "internal":
                        pair = users_by_id.get(item.get("user_id", ""))
                        if not pair:
                            raise RuntimeError(f"Immich user {item.get('user_id')} not found")
                        inst, user = pair
                        item_lg = inst.load_guard
                        item_label = inst.name
                        worker.instance_id = inst.id
                        worker.instance_name = inst.name
                        worker.load_threshold = item_lg.max_load_threshold
                        item_q_fn = (lambda i=inst: _immich_queue_count(inst=i)) if item_lg.check_immich_jobs else None
                        load_cb = _make_load_cb(item_lg.max_load_threshold, item_label)
                        await self.load_guard.wait_if_overloaded(
                            item_lg,
                            stop_event=self._stop_event,
                            on_state_change=load_cb,
                            immich_queue_fn=item_q_fn,
                        )
                        if self._stop_event.is_set():
                            return
                        await self._process_internal_item(
                            cfg,
                            user,
                            item,
                            eff_profile,
                            dry_run,
                            strip_live_only,
                            job_id,
                            worker,
                            load_cb,
                            item_q_fn,
                            item_lg,
                        )
                    else:
                        ext_cfg = ext_by_id.get(item.get("source_id", ""))
                        if not ext_cfg:
                            raise RuntimeError(f"External source {item.get('source_id')} not found")
                        linked_inst = cfg.get_instance(ext_cfg.immich_instance_id) if ext_cfg.immich_instance_id else None
                        item_lg = linked_inst.load_guard if linked_inst else ext_cfg.load_guard
                        item_label = linked_inst.name if linked_inst else ext_cfg.name
                        worker.instance_id = linked_inst.id if linked_inst else ext_cfg.id
                        worker.instance_name = item_label
                        worker.load_threshold = item_lg.max_load_threshold
                        item_q_fn = (
                            (lambda i=linked_inst, e=ext_cfg: _immich_queue_count(inst=i, ext_cfg=e))
                            if item_lg.check_immich_jobs
                            else None
                        )
                        load_cb = _make_load_cb(item_lg.max_load_threshold, item_label)
                        await self.load_guard.wait_if_overloaded(
                            item_lg,
                            stop_event=self._stop_event,
                            on_state_change=load_cb,
                            immich_queue_fn=item_q_fn,
                        )
                        if self._stop_event.is_set():
                            return
                        await self._process_external_item(
                            cfg, ext_cfg, item, eff_profile, dry_run, strip_live_only, job_id, worker, load_cb
                        )
                        touched_ext_sources.add(ext_cfg.id)

                except Exception as exc:
                    self.state.processed += 1
                    self.state.failed += 1
                    self._mark_worker_outcome(
                        worker,
                        status="failed",
                        filename=worker.asset_name,
                        action_type=action_type,
                        original_path=item.get("original_path", ""),
                        original_size=int(item.get("size_bytes", 0)),
                        reason=str(exc),
                        user_or_share=item.get("user_name") or item.get("source_name") or "",
                    )
                    await self.log("error", f"Failed {worker.asset_name}: {exc}")
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": mode,
                            "action_type": action_type,
                            "user_or_share": item.get("user_name") or item.get("source_name") or "",
                            "profile_id": eff_profile.id,
                            "original_id": item.get("id", ""),
                            "original_path": item.get("original_path", ""),
                            "original_size": item.get("size_bytes", 0),
                            "status": "failed",
                            "dry_run": dry_run,
                            "error_log": str(exc),
                        }
                    )
                finally:
                    if acquired_mem_lock:
                        video_mem_lock.release()
                    worker.status = "done"
                    if worker.outcome == "success":
                        worker.stage = "Completed"
                        worker.progress_pct = 100.0
                    elif worker.outcome == "skipped":
                        worker.stage = "Skipped"
                        worker.progress_pct = 100.0
                    elif worker.outcome == "failed":
                        worker.stage = "Failed"
                    else:
                        worker.stage = "Temp Cleanup"
                    self.db.update_job(
                        job_id,
                        processed_items=self.state.processed,
                        succeeded_items=self.state.succeeded,
                        skipped_items=self.state.skipped,
                        failed_items=self.state.failed,
                        bytes_saved=self.state.bytes_saved,
                    )
                    await self.emit_state()

        try:
            tasks = [asyncio.create_task(_process_one(i, item)) for i, item in enumerate(items)]
            await asyncio.gather(*tasks)

            # Optional Post-Batch Immich External Library Scan
            if mode == "external" and trigger_external_scan and not dry_run and not self._stop_event.is_set():
                for sid in touched_ext_sources:
                    ext_cfg = ext_by_id.get(sid)
                    if not ext_cfg or not ext_cfg.immich_library_id:
                        continue
                    creds = resolve_admin_immich_credentials(cfg, external_source=ext_cfg)
                    if creds:
                        scan_url, scan_key, _lbl = creds
                        linked_inst = cfg.get_instance(ext_cfg.immich_instance_id) if ext_cfg.immich_instance_id else None
                        scan_lg = linked_inst.load_guard if linked_inst else ext_cfg.load_guard
                        await self.load_guard.wait_if_overloaded(
                            scan_lg,
                            stop_event=self._stop_event,
                            on_state_change=_make_load_cb(scan_lg.max_load_threshold, ext_cfg.name),
                        )
                        client = ImmichClient(scan_url, scan_key)
                        await client.trigger_library_scan(ext_cfg.immich_library_id)
                        await self.log("info", f"Triggered Immich External Library scan for {ext_cfg.name}")

            final_status = "stopped" if self._stop_event.is_set() else "completed"
            report = self.db.build_job_report(job_id)
            self.state.report = report
            self.db.update_job(
                job_id,
                status=final_status,
                finished_at=datetime.now(timezone.utc).isoformat(),
                processed_items=self.state.processed,
                succeeded_items=self.state.succeeded,
                skipped_items=self.state.skipped,
                failed_items=self.state.failed,
                bytes_saved=self.state.bytes_saved,
                report_json=json.dumps(report),
            )
            await self.log(
                "info",
                f"Batch {final_status}: {self.state.succeeded} succeeded, {self.state.skipped} skipped, {self.state.failed} failed, saved {self.state.bytes_saved} bytes",
            )
            await self._send_webhook(cfg, final_status)
        except Exception as exc:
            self.db.update_job(
                job_id,
                status="failed",
                finished_at=datetime.now(timezone.utc).isoformat(),
                error_message=str(exc),
            )
            await self.log("error", f"Batch aborted with error: {exc}")
            await self._send_webhook(cfg, "failed", str(exc))
        finally:
            self.power_guard.stop()
            self.state.running = False
            self.state.paused_by_load = False
            self.state.paused_by_user = False
            # Automatic post-run ./.temp wipe
            self.temp_mgr.shutdown_wipe()
            await self.emit_state()

    async def _upload_and_transfer_immich_asset(
        self,
        client: ImmichClient,
        asset_id: str,
        dst_local: Path,
        item: dict[str, Any],
        *,
        profile_id: str = "",
        duration_ms: int | float | None = None,
    ) -> str:
        """Upload replacement asset, verify remotely, and transfer all Immich metadata (albums, shared links, tags, UI edits, stacks)."""
        full_orig = await client.get_asset(asset_id)
        orig_exif = full_orig.get("exifInfo") or {}
        uploaded = await client.upload_asset(
            dst_local,
            file_created_at=item.get("file_created_at") or datetime.now(timezone.utc).isoformat(),
            file_modified_at=item.get("file_modified_at") or datetime.now(timezone.utc).isoformat(),
            is_favorite=bool(full_orig.get("isFavorite", item.get("is_favorite"))),
            duration_ms=duration_ms,
            profile_id=profile_id,
        )
        new_id = uploaded.get("id", "")
        if not new_id or new_id == asset_id:
            raise RuntimeError(
                f"Immich upload did not return a distinct new asset ID (got '{new_id}') — original preserved"
            )
        remote_new = await client.get_asset(new_id)
        if remote_new.get("id") != new_id or remote_new.get("isTrashed"):
            raise RuntimeError(f"Uploaded replacement {new_id} failed remote verification — original preserved")

        # Immich v4 atomic copy (preserves albums, favorite, sharedLinks, sidecar, stack) with v2/v3 fallback
        copied_atomically = False
        if hasattr(client, "copy_asset_metadata"):
            copied_atomically = await client.copy_asset_metadata(
                asset_id,
                new_id,
                albums=True,
                favorite=True,
                shared_links=True,
                sidecar=True,
                stack=True,
            )
        if not copied_atomically:
            albums = await client.get_asset_albums(asset_id)
            for alb in albums:
                if alb.get("id"):
                    await client.add_asset_to_album(alb["id"], new_id)

        tag_ids = [t["id"] for t in (full_orig.get("tags") or []) if t.get("id")]
        if tag_ids:
            await client.assign_tags([new_id], tag_ids)

        upd: dict[str, Any] = {}
        if orig_exif.get("description") or item.get("description"):
            upd["description"] = orig_exif.get("description") or item["description"]
        if full_orig.get("isArchived") or full_orig.get("visibility") == "archive" or item.get("is_archived"):
            upd["visibility"] = "archive"
        if orig_exif.get("rating") is not None or item.get("rating") is not None:
            upd["rating"] = orig_exif.get("rating") if orig_exif.get("rating") is not None else item["rating"]
        if orig_exif.get("dateTimeOriginal"):
            upd["dateTimeOriginal"] = orig_exif["dateTimeOriginal"]
        if orig_exif.get("latitude") is not None and orig_exif.get("longitude") is not None:
            upd["latitude"] = orig_exif["latitude"]
            upd["longitude"] = orig_exif["longitude"]
        if upd:
            await client.update_asset(new_id, upd)

        if hasattr(client, "is_v4") and await client.is_v4() and hasattr(client, "set_asset_metadata"):
            await client.set_asset_metadata(
                new_id,
                "immichslim",
                {"optimized": True, "version": "1.2.0", "profile": profile_id or "default"},
            )

        if not copied_atomically:
            stack_id = (full_orig.get("stack") or {}).get("id") or full_orig.get("stackId") or item.get("stack_id")
            if stack_id:
                try:
                    stack_data = await client.get_stack(stack_id)
                    stack_assets = [a["id"] for a in stack_data.get("assets", []) if a.get("id") and a.get("id") != asset_id]
                    await client.create_stack([new_id, *stack_assets])
                except Exception:
                    pass
        return new_id

    async def _process_internal_item(
        self,
        cfg: RootConfig,
        user: ImmichUserConfig,
        item: dict[str, Any],
        profile: ConversionProfile,
        dry_run: bool,
        strip_live_only: bool,
        job_id: str,
        worker: WorkerState,
        load_cb: Any,
        immich_queue_fn: Any = None,
        load_guard_cfg: LoadGuardConfig | None = None,
    ) -> None:
        active_lg = load_guard_cfg or cfg.get_primary_load_guard()[1]
        client = ImmichClient(user.server_url, user.api_key)
        asset_id = item["id"]
        filename = item["filename"]
        do_live_strip = item.get("eligible_live_strip") and (profile.live_photo.policy == "strip" or strip_live_only)

        # Step A: Live Photo -> Still Photo (iOS API-Safe or Android Motion Photo strip)
        if do_live_strip:
            if item.get("is_android_motion_photo"):
                worker.stage = "Encode / Strip Live MOV"
                worker.progress_pct = 50.0
                await self.emit_state()
                if dry_run:
                    est_mp = int(item.get("live_photo_video_size") or int(item.get("size_bytes", 0) * 0.45))
                    self.state.processed += 1
                    self.state.succeeded += 1
                    self.state.bytes_saved += est_mp
                    self._mark_worker_outcome(
                        worker,
                        status="success",
                        filename=filename,
                        action_type="android_motion_strip",
                        original_path=filename,
                        new_path=filename,
                        original_size=item.get("size_bytes", 0),
                        new_size=max(0, item.get("size_bytes", 0) - est_mp),
                        bytes_saved=est_mp,
                        reason=f"Dry-run Motion Photo strip (est. -{est_mp} B)",
                        user_or_share=user.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "internal",
                            "action_type": "android_motion_strip",
                            "user_or_share": user.name,
                            "profile_id": profile.id,
                            "original_id": asset_id,
                            "original_path": filename,
                            "new_path": filename,
                            "original_size": item.get("size_bytes", 0),
                            "new_size": max(0, item.get("size_bytes", 0) - est_mp),
                            "bytes_saved": est_mp,
                            "status": "success",
                            "dry_run": True,
                        }
                    )
                    await self.log("info", f"[DRY-RUN] Would strip Android Motion Photo MP4 from {filename}")
                    return

                loop = asyncio.get_running_loop()
                with self.temp_mgr.asset_scope(f"int_mp_{asset_id}_{uuid.uuid4().hex[:6]}") as work_dir:
                    src_local = work_dir / filename
                    dst_local = work_dir / f"stripped_{filename}"
                    orig_size = await client.download_original(asset_id, src_local)
                    mp_info = await loop.run_in_executor(None, detect_android_motion_photo, src_local)
                    if mp_info:
                        await loop.run_in_executor(None, strip_android_motion_photo, src_local, dst_local)
                        ver = await loop.run_in_executor(None, verify_converted_media, src_local, dst_local, "photo")
                        if not ver.ok:
                            raise RuntimeError(f"Motion Photo verification failed: {ver.reason}")
                        new_size = dst_local.stat().st_size
                        bytes_saved = max(0, orig_size - new_size)
                        await self.load_guard.wait_if_overloaded(
                            active_lg, self._stop_event, load_cb, immich_queue_fn=immich_queue_fn
                        )
                        new_id = await self._upload_and_transfer_immich_asset(
                            client,
                            asset_id,
                            dst_local,
                            item,
                            profile_id=profile.id,
                        )
                        await client.trash_assets([asset_id])
                        self.state.processed += 1
                        self.state.succeeded += 1
                        self.state.bytes_saved += bytes_saved
                        self._mark_worker_outcome(
                            worker,
                            status="success",
                            filename=filename,
                            action_type="android_motion_strip",
                            original_path=filename,
                            new_path=filename,
                            original_size=orig_size,
                            new_size=new_size,
                            bytes_saved=bytes_saved,
                            reason="Stripped embedded Android Motion Photo video",
                            user_or_share=user.name,
                        )
                        self.db.record_asset(
                            {
                                "job_id": job_id,
                                "mode": "internal",
                                "action_type": "android_motion_strip",
                                "user_or_share": user.name,
                                "profile_id": profile.id,
                                "original_id": asset_id,
                                "original_path": filename,
                                "new_id": new_id,
                                "new_path": filename,
                                "original_size": orig_size,
                                "new_size": new_size,
                                "bytes_saved": bytes_saved,
                                "status": "success",
                                "dry_run": False,
                            }
                        )
                        await self.log("info", f"Stripped Android Motion Photo MP4 from {filename} (saved {bytes_saved} B)")
                        return

            worker.stage = "Encode / Strip Live MOV"
            await self.emit_state()
            mov_id = item.get("live_photo_video_id", "")
            mov_size = int(item.get("live_photo_video_size") or 0)
            if not dry_run and mov_id:
                await self.load_guard.wait_if_overloaded(
                    active_lg, self._stop_event, load_cb, immich_queue_fn=immich_queue_fn
                )
                await client.strip_live_photo_companion(asset_id, mov_id)
            self.state.succeeded += 1
            self.state.bytes_saved += mov_size
            self.db.record_asset(
                {
                    "job_id": job_id,
                    "mode": "internal",
                    "action_type": "live_photo_strip",
                    "user_or_share": user.name,
                    "profile_id": profile.id,
                    "original_id": mov_id or asset_id,
                    "original_path": f"{filename} (Live .MOV companion)",
                    "new_id": asset_id,
                    "new_path": filename,
                    "original_size": mov_size,
                    "new_size": 0,
                    "bytes_saved": mov_size,
                    "live_photo_paired_still": filename,
                    "status": "success",
                    "dry_run": dry_run,
                }
            )
            await self.log("info", f"{'[DRY-RUN] ' if dry_run else ''}Stripped Live Photo .MOV for {filename} (saved {mov_size} B)")
            if strip_live_only or not item.get("eligible_convert"):
                self.state.processed += 1
                self._mark_worker_outcome(
                    worker,
                    status="success",
                    filename=filename,
                    action_type="live_photo_strip",
                    original_path=f"{filename} (Live .MOV companion)",
                    new_path=filename,
                    original_size=mov_size,
                    new_size=0,
                    bytes_saved=mov_size,
                    reason="Unlinked and trashed Live Photo .MOV companion",
                    user_or_share=user.name,
                )
                return
            # Sequential photo/video conversion follows: do not double-count succeeded
            self.state.succeeded -= 1

        if strip_live_only or not item.get("eligible_convert"):
            self.state.processed += 1
            self.state.skipped += 1
            self._mark_worker_outcome(
                worker,
                status="skipped",
                filename=filename,
                action_type=item.get("media_type", "photo") + "_convert",
                original_path=filename,
                original_size=int(item.get("size_bytes", 0)),
                reason="Live-strip-only mode" if strip_live_only else "Does not meet profile conversion rules",
                user_or_share=user.name,
            )
            return

        media_type = item["media_type"]
        out_name = build_output_filename(filename, media_type, profile)

        if dry_run:
            self.state.processed += 1
            self.state.succeeded += 1
            est_saved = int(item.get("size_bytes", 0) * (0.45 if media_type == "video" else 0.35))
            self.state.bytes_saved += est_saved
            self._mark_worker_outcome(
                worker,
                status="success",
                filename=filename,
                action_type=f"{media_type}_convert",
                original_path=filename,
                new_path=out_name,
                original_size=item.get("size_bytes", 0),
                new_size=max(0, item.get("size_bytes", 0) - est_saved),
                bytes_saved=est_saved,
                reason=f"Dry-run: {filename} -> {out_name}",
                user_or_share=user.name,
            )
            self.db.record_asset(
                {
                    "job_id": job_id,
                    "mode": "internal",
                    "action_type": f"{media_type}_convert",
                    "user_or_share": user.name,
                    "profile_id": profile.id,
                    "original_id": asset_id,
                    "original_path": filename,
                    "new_path": out_name,
                    "original_size": item.get("size_bytes", 0),
                    "new_size": max(0, item.get("size_bytes", 0) - est_saved),
                    "bytes_saved": est_saved,
                    "hdr_flag": item.get("is_hdr", False),
                    "status": "success",
                    "dry_run": True,
                }
            )
            await self.log("info", f"[DRY-RUN] Would convert {filename} -> {out_name}")
            return

        if not dry_run:
            if cfg.performance.skip_edited_assets and hasattr(client, "get_asset_edits"):
                edits = await client.get_asset_edits(asset_id)
                if edits:
                    reason = "Skipped (asset has non-destructive edits in Immich)"
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=filename,
                        action_type=f"{media_type}_convert",
                        original_path=filename,
                        original_size=int(item.get("size_bytes", 0)),
                        reason=reason,
                        user_or_share=user.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "internal",
                            "action_type": f"{media_type}_convert",
                            "user_or_share": user.name,
                            "profile_id": profile.id,
                            "settings_sig": compute_action_settings_signature(
                                f"{media_type}_convert", profile, cfg.performance.min_savings_percent
                            ),
                            "original_id": asset_id,
                            "original_path": filename,
                            "original_size": int(item.get("size_bytes", 0)),
                            "status": "skipped",
                            "dry_run": False,
                            "error_log": reason,
                        }
                    )
                    await self.log("info", f"{reason}: {filename}")
                    return

            if cfg.performance.skip_manual_faces and hasattr(client, "get_asset_faces"):
                faces = await client.get_asset_faces(asset_id)
                if any(str(f.get("sourceType") or "").lower() == "manual" for f in faces):
                    reason = "Skipped (asset has manual People/face tags)"
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=filename,
                        action_type=f"{media_type}_convert",
                        original_path=filename,
                        original_size=int(item.get("size_bytes", 0)),
                        reason=reason,
                        user_or_share=user.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "internal",
                            "action_type": f"{media_type}_convert",
                            "user_or_share": user.name,
                            "profile_id": profile.id,
                            "settings_sig": compute_action_settings_signature(
                                f"{media_type}_convert", profile, cfg.performance.min_savings_percent
                            ),
                            "original_id": asset_id,
                            "original_path": filename,
                            "original_size": int(item.get("size_bytes", 0)),
                            "status": "skipped",
                            "dry_run": False,
                            "error_log": reason,
                        }
                    )
                    await self.log("info", f"{reason}: {filename}")
                    return

            if media_type == "video":
                pre_skip = should_skip_bitrate_pre_download(
                    str(item.get("codec") or ""),
                    int(item.get("width") or 0),
                    int(item.get("height") or 0),
                    int(item.get("size_bytes") or 0),
                    float(item.get("duration") or 0.0),
                    float(item.get("fps") or 0.0),
                    profile.video,
                )
                if pre_skip:
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=filename,
                        action_type="video_convert",
                        original_path=filename,
                        original_size=int(item.get("size_bytes", 0)),
                        reason=pre_skip,
                        user_or_share=user.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "internal",
                            "action_type": "video_convert",
                            "user_or_share": user.name,
                            "profile_id": profile.id,
                            "settings_sig": compute_action_settings_signature(
                                "video_convert", profile, cfg.performance.min_savings_percent
                            ),
                            "original_id": asset_id,
                            "original_path": filename,
                            "original_size": int(item.get("size_bytes", 0)),
                            "status": "skipped",
                            "dry_run": False,
                            "error_log": pre_skip,
                        }
                    )
                    await self.log("info", f"{pre_skip}: {filename}")
                    return

        loop = asyncio.get_running_loop()
        with self.temp_mgr.asset_scope(f"int_{asset_id}_{uuid.uuid4().hex[:6]}") as work_dir:
            src_local = work_dir / filename
            dst_local = work_dir / out_name

            worker.stage = "Download"
            worker.progress_pct = 20.0
            await self.emit_state()
            orig_size = await client.download_original(asset_id, src_local)

            worker.stage = "Probe"
            worker.progress_pct = 35.0
            await self.emit_state()
            if media_type == "photo" and profile.photo.skip_hdr_gain_map_photos:
                has_gm = await loop.run_in_executor(None, detect_hdr_gain_map_photo, src_local)
                if has_gm:
                    reason = "Skipped (photo contains HDR gain map)"
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=filename,
                        action_type="photo_convert",
                        original_path=filename,
                        original_size=orig_size,
                        reason=reason,
                        user_or_share=user.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "internal",
                            "action_type": "photo_convert",
                            "user_or_share": user.name,
                            "profile_id": profile.id,
                            "settings_sig": compute_action_settings_signature(
                                "photo_convert", profile, cfg.performance.min_savings_percent
                            ),
                            "original_id": asset_id,
                            "original_path": filename,
                            "original_size": orig_size,
                            "status": "skipped",
                            "dry_run": False,
                            "error_log": reason,
                        }
                    )
                    await self.log("info", f"{reason}: {filename}")
                    return
            orig_probe = await loop.run_in_executor(None, probe_media, src_local)
            if media_type == "video":
                smart_skip = should_skip_video_smart(orig_probe, profile.video)
                if smart_skip:
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=filename,
                        action_type="video_convert",
                        original_path=filename,
                        original_size=orig_size,
                        reason=smart_skip,
                        user_or_share=user.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "internal",
                            "action_type": "video_convert",
                            "user_or_share": user.name,
                            "profile_id": profile.id,
                            "settings_sig": compute_action_settings_signature(
                                "video_convert", profile, cfg.performance.min_savings_percent
                            ),
                            "original_id": asset_id,
                            "original_path": filename,
                            "original_size": orig_size,
                            "status": "skipped",
                            "dry_run": False,
                            "error_log": smart_skip,
                        }
                    )
                    await self.log("info", f"{smart_skip}: {filename}")
                    return
            orig_meta_raw = await loop.run_in_executor(None, get_exiftool().read_metadata, src_local)
            orig_meta_summary = summarize_metadata(orig_meta_raw, orig_probe)

            worker.stage = "Encode / Strip Live MOV"
            worker.progress_pct = 55.0 if media_type == "photo" else 40.0
            await self.emit_state()

            def _progress_cb(pct: float, fps: float) -> None:
                worker.progress_pct = max(40.0, min(84.0, 40.0 + pct * 0.44))
                worker.fps = fps

            if media_type == "photo":
                enc_info = await loop.run_in_executor(None, convert_photo, src_local, dst_local, profile.photo)
            else:
                enc_info = await loop.run_in_executor(
                    None,
                    convert_video,
                    src_local,
                    dst_local,
                    profile.video,
                    orig_probe,
                    None,
                    _progress_cb,
                    lambda: self._stop_event.is_set(),
                )

            worker.stage = "Verify"
            worker.progress_pct = 85.0
            await self.emit_state()
            ver = await loop.run_in_executor(
                None, verify_converted_media, src_local, dst_local, media_type, None, orig_probe
            )
            if not ver.ok:
                raise RuntimeError(f"Verification failed: {ver.reason}")

            new_size = dst_local.stat().st_size
            savings_pct = ((orig_size - new_size) / orig_size * 100.0) if orig_size > 0 else 0.0
            larger_or_equal = new_size >= orig_size
            below_min_pct = cfg.performance.min_savings_percent > 0 and savings_pct < cfg.performance.min_savings_percent
            if larger_or_equal or below_min_pct:
                if larger_or_equal:
                    diff_pct = ((new_size - orig_size) / orig_size * 100.0) if orig_size > 0 else 0.0
                    reason_msg = (
                        f"Skipped (converted file is {diff_pct:.1f}% larger than original — kept original)"
                        if new_size > orig_size
                        else "Skipped (converted file is not smaller than original — kept original)"
                    )
                else:
                    reason_msg = f"Skipped (minimal savings: {savings_pct:.1f}% < {cfg.performance.min_savings_percent}%)"
                self.state.processed += 1
                self.state.skipped += 1
                self._mark_worker_outcome(
                    worker,
                    status="skipped",
                    filename=filename,
                    action_type=f"{media_type}_convert",
                    original_path=filename,
                    original_size=orig_size,
                    new_size=new_size,
                    reason=reason_msg,
                    user_or_share=user.name,
                )
                self.db.record_asset(
                    {
                        "job_id": job_id,
                        "mode": "internal",
                        "action_type": f"{media_type}_convert",
                        "user_or_share": user.name,
                        "profile_id": profile.id,
                        "settings_sig": compute_action_settings_signature(
                            f"{media_type}_convert", profile, cfg.performance.min_savings_percent
                        ),
                        "original_id": asset_id,
                        "original_path": filename,
                        "original_size": orig_size,
                        "new_size": new_size,
                        "bytes_saved": 0,
                        "status": "skipped",
                        "dry_run": False,
                        "error_log": reason_msg,
                    }
                )
                await self.log("info", f"{reason_msg}: {filename}")
                return

            new_probe = await loop.run_in_executor(None, probe_media, dst_local)
            new_meta_raw = await loop.run_in_executor(None, get_exiftool().read_metadata, dst_local)
            new_meta_summary = summarize_metadata(new_meta_raw, new_probe)

            worker.stage = "Load Check"
            worker.progress_pct = 88.0
            await self.emit_state()
            await self.load_guard.wait_if_overloaded(
                active_lg, self._stop_event, load_cb, immich_queue_fn=immich_queue_fn
            )

            worker.stage = "Upload/Write"
            worker.progress_pct = 92.0
            await self.emit_state()
            new_id = await self._upload_and_transfer_immich_asset(
                client,
                asset_id,
                dst_local,
                item,
                profile_id=profile.id,
                duration_ms=int(round(orig_probe.duration_sec * 1000)) if media_type == "video" and orig_probe.duration_sec > 0 else None,
            )

            worker.stage = "Safe Trash"
            worker.progress_pct = 97.0
            await self.emit_state()
            await client.trash_assets([asset_id])

            bytes_saved = max(0, orig_size - new_size)
            self.state.processed += 1
            self.state.succeeded += 1
            self.state.bytes_saved += bytes_saved
            self._mark_worker_outcome(
                worker,
                status="success",
                filename=filename,
                action_type=f"{media_type}_convert",
                original_path=filename,
                new_path=out_name,
                original_size=orig_size,
                new_size=new_size,
                bytes_saved=bytes_saved,
                reason=f"Converted to {out_name} (-{savings_pct:.1f}%)",
                user_or_share=user.name,
                codec=new_probe.codec_name,
                encoding_fps=float(enc_info.get("encoding_fps", 0.0)),
            )
            self.db.record_asset(
                {
                    "job_id": job_id,
                    "mode": "internal",
                    "action_type": f"{media_type}_convert",
                    "user_or_share": user.name,
                    "profile_id": profile.id,
                    "original_id": asset_id,
                    "original_path": filename,
                    "new_id": new_id,
                    "new_path": out_name,
                    "original_size": orig_size,
                    "new_size": new_size,
                    "bytes_saved": bytes_saved,
                    "hdr_flag": orig_probe.is_hdr,
                    "hdr_format": orig_probe.hdr_format,
                    "codec": new_probe.codec_name,
                    "encoder": enc_info.get("encoder") or enc_info.get("engine", ""),
                    "encoding_fps": enc_info.get("encoding_fps", 0.0),
                    "original_meta": orig_meta_summary,
                    "new_meta": new_meta_summary,
                    "status": "success",
                    "dry_run": False,
                }
            )
            await self.log("info", f"Converted {filename} -> {out_name} (saved {bytes_saved} B, {savings_pct:.1f}%)")

    async def _process_external_item(
        self,
        cfg: RootConfig,
        ext_cfg: ExternalSourceConfig,
        item: dict[str, Any],
        profile: ConversionProfile,
        dry_run: bool,
        strip_live_only: bool,
        job_id: str,
        worker: WorkerState,
        load_cb: Any,
    ) -> None:
        backend = get_storage_backend(ext_cfg)
        rel_path = item["original_path"]
        filename = item["filename"]
        do_live_strip = item.get("eligible_live_strip") and (profile.live_photo.policy == "strip" or strip_live_only)

        if do_live_strip:
            if item.get("is_android_motion_photo"):
                worker.stage = "Encode / Strip Live MOV"
                worker.progress_pct = 50.0
                await self.emit_state()
                if dry_run:
                    est_mp = int(item.get("live_photo_video_size") or int(item.get("size_bytes", 0) * 0.45))
                    self.state.processed += 1
                    self.state.succeeded += 1
                    self.state.bytes_saved += est_mp
                    self._mark_worker_outcome(
                        worker,
                        status="success",
                        filename=filename,
                        action_type="android_motion_strip",
                        original_path=rel_path,
                        new_path=rel_path,
                        original_size=item.get("size_bytes", 0),
                        new_size=max(0, item.get("size_bytes", 0) - est_mp),
                        bytes_saved=est_mp,
                        reason=f"Dry-run Motion Photo strip (est. -{est_mp} B)",
                        user_or_share=ext_cfg.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "external",
                            "action_type": "android_motion_strip",
                            "user_or_share": ext_cfg.name,
                            "profile_id": profile.id,
                            "original_path": rel_path,
                            "new_path": rel_path,
                            "original_size": item.get("size_bytes", 0),
                            "new_size": max(0, item.get("size_bytes", 0) - est_mp),
                            "bytes_saved": est_mp,
                            "status": "success",
                            "dry_run": True,
                        }
                    )
                    await self.log("info", f"[DRY-RUN] Would strip Android Motion Photo MP4 from {rel_path}")
                    return

                loop = asyncio.get_running_loop()
                with self.temp_mgr.asset_scope(f"ext_mp_{uuid.uuid4().hex[:8]}") as work_dir:
                    src_local = work_dir / filename
                    dst_local = work_dir / f"stripped_{filename}"
                    await loop.run_in_executor(None, backend.copy_to_temp, rel_path, src_local)
                    orig_size = src_local.stat().st_size
                    await loop.run_in_executor(None, strip_android_motion_photo, src_local, dst_local)
                    ver = await loop.run_in_executor(None, verify_converted_media, src_local, dst_local, "photo")
                    if not ver.ok:
                        raise RuntimeError(f"Motion Photo verification failed: {ver.reason}")
                    new_size = dst_local.stat().st_size
                    bytes_saved = max(0, orig_size - new_size)
                    moved_trash_rel = ""
                    if ext_cfg.trash_mode != "direct_delete":
                        moved_trash_rel = await loop.run_in_executor(None, backend.move_to_mirror_trash, rel_path)
                    try:
                        await loop.run_in_executor(None, backend.write_from_temp, dst_local, rel_path)
                    except Exception:
                        if moved_trash_rel:
                            try:
                                await loop.run_in_executor(None, backend.restore_from_mirror_trash, moved_trash_rel)
                            except Exception:
                                pass
                        raise
                    self.state.processed += 1
                    self.state.succeeded += 1
                    self.state.bytes_saved += bytes_saved
                    self._mark_worker_outcome(
                        worker,
                        status="success",
                        filename=filename,
                        action_type="android_motion_strip",
                        original_path=rel_path,
                        new_path=rel_path,
                        original_size=orig_size,
                        new_size=new_size,
                        bytes_saved=bytes_saved,
                        reason="Stripped embedded Android Motion Photo video",
                        user_or_share=ext_cfg.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "external",
                            "action_type": "android_motion_strip",
                            "user_or_share": ext_cfg.name,
                            "profile_id": profile.id,
                            "original_path": rel_path,
                            "new_path": rel_path,
                            "original_size": orig_size,
                            "new_size": new_size,
                            "bytes_saved": bytes_saved,
                            "status": "success",
                            "dry_run": False,
                        }
                    )
                    await self.log("info", f"Stripped Android Motion Photo MP4 from {rel_path} (saved {bytes_saved} B)")
                    return

            worker.stage = "Safe Trash"
            worker.progress_pct = 90.0
            await self.emit_state()
            trash_rel = ""
            if not dry_run:
                if ext_cfg.trash_mode == "direct_delete":
                    backend.delete_file(rel_path)
                else:
                    trash_rel = backend.move_to_mirror_trash(rel_path)
            size_b = int(item.get("size_bytes", 0))
            self.state.processed += 1
            self.state.succeeded += 1
            self.state.bytes_saved += size_b
            self._mark_worker_outcome(
                worker,
                status="success",
                filename=filename,
                action_type="live_photo_strip",
                original_path=rel_path,
                new_path=trash_rel or "(deleted)",
                original_size=size_b,
                new_size=0,
                bytes_saved=size_b,
                reason="Stripped paired Live Photo .MOV companion",
                user_or_share=ext_cfg.name,
            )
            self.db.record_asset(
                {
                    "job_id": job_id,
                    "mode": "external",
                    "action_type": "live_photo_strip",
                    "user_or_share": ext_cfg.name,
                    "profile_id": profile.id,
                    "original_path": rel_path,
                    "new_path": trash_rel or "(deleted)",
                    "original_size": size_b,
                    "new_size": 0,
                    "bytes_saved": size_b,
                    "live_photo_paired_still": item.get("live_photo_paired_still", ""),
                    "live_photo_duration_sec": item.get("live_photo_duration_sec"),
                    "status": "success",
                    "dry_run": dry_run,
                }
            )
            await self.log(
                "info",
                f"{'[DRY-RUN] ' if dry_run else ''}Stripped External Live .MOV {rel_path} "
                f"(paired={item.get('live_photo_paired_still')}, dur={item.get('live_photo_duration_sec')}s)",
            )
            return

        if strip_live_only or not item.get("eligible_convert"):
            self.state.processed += 1
            self.state.skipped += 1
            self._mark_worker_outcome(
                worker,
                status="skipped",
                filename=filename,
                action_type=item.get("media_type", "photo") + "_convert",
                original_path=rel_path,
                original_size=int(item.get("size_bytes", 0)),
                reason="Live-strip-only mode" if strip_live_only else "Does not meet profile conversion rules",
                user_or_share=ext_cfg.name,
            )
            return

        media_type = item["media_type"]
        out_name = build_output_filename(filename, media_type, profile)
        parent_rel = str(Path(rel_path).parent)
        out_rel = out_name if parent_rel in ("", ".") else str(Path(parent_rel) / out_name)

        if dry_run:
            self.state.processed += 1
            self.state.succeeded += 1
            est_saved = int(item.get("size_bytes", 0) * (0.45 if media_type == "video" else 0.35))
            self.state.bytes_saved += est_saved
            self._mark_worker_outcome(
                worker,
                status="success",
                filename=filename,
                action_type=f"{media_type}_convert",
                original_path=rel_path,
                new_path=out_rel,
                original_size=item.get("size_bytes", 0),
                new_size=max(0, item.get("size_bytes", 0) - est_saved),
                bytes_saved=est_saved,
                reason=f"Dry-run: {rel_path} -> {out_rel}",
                user_or_share=ext_cfg.name,
            )
            self.db.record_asset(
                {
                    "job_id": job_id,
                    "mode": "external",
                    "action_type": f"{media_type}_convert",
                    "user_or_share": ext_cfg.name,
                    "profile_id": profile.id,
                    "original_path": rel_path,
                    "new_path": out_rel,
                    "original_size": item.get("size_bytes", 0),
                    "new_size": max(0, item.get("size_bytes", 0) - est_saved),
                    "bytes_saved": est_saved,
                    "status": "success",
                    "dry_run": True,
                }
            )
            await self.log("info", f"[DRY-RUN] Would convert {rel_path} -> {out_rel}")
            return

        loop = asyncio.get_running_loop()
        with self.temp_mgr.asset_scope(f"ext_{uuid.uuid4().hex[:8]}") as work_dir:
            src_local = work_dir / filename
            dst_local = work_dir / out_name

            worker.stage = "Download"
            worker.progress_pct = 20.0
            await self.emit_state()
            await loop.run_in_executor(None, backend.copy_to_temp, rel_path, src_local)
            orig_size = src_local.stat().st_size

            worker.stage = "Probe"
            worker.progress_pct = 35.0
            await self.emit_state()
            orig_probe = await loop.run_in_executor(None, probe_media, src_local)
            if media_type == "video":
                smart_skip = should_skip_video_smart(orig_probe, profile.video)
                if smart_skip:
                    self.state.processed += 1
                    self.state.skipped += 1
                    self._mark_worker_outcome(
                        worker,
                        status="skipped",
                        filename=filename,
                        action_type="video_convert",
                        original_path=rel_path,
                        original_size=orig_size,
                        reason=smart_skip,
                        user_or_share=ext_cfg.name,
                    )
                    self.db.record_asset(
                        {
                            "job_id": job_id,
                            "mode": "external",
                            "action_type": "video_convert",
                            "user_or_share": ext_cfg.name,
                            "profile_id": profile.id,
                            "settings_sig": compute_action_settings_signature(
                                "video_convert", profile, cfg.performance.min_savings_percent
                            ),
                            "original_path": rel_path,
                            "original_size": orig_size,
                            "status": "skipped",
                            "dry_run": False,
                            "error_log": smart_skip,
                        }
                    )
                    await self.log("info", f"{smart_skip}: {rel_path}")
                    return
            orig_meta_raw = await loop.run_in_executor(None, get_exiftool().read_metadata, src_local)
            orig_meta_summary = summarize_metadata(orig_meta_raw, orig_probe)

            worker.stage = "Encode / Strip Live MOV"
            worker.progress_pct = 55.0 if media_type == "photo" else 40.0
            await self.emit_state()

            def _progress_cb(pct: float, fps: float) -> None:
                worker.progress_pct = max(40.0, min(84.0, 40.0 + pct * 0.44))
                worker.fps = fps

            if media_type == "photo":
                enc_info = await loop.run_in_executor(None, convert_photo, src_local, dst_local, profile.photo)
            else:
                enc_info = await loop.run_in_executor(
                    None,
                    convert_video,
                    src_local,
                    dst_local,
                    profile.video,
                    orig_probe,
                    None,
                    _progress_cb,
                    lambda: self._stop_event.is_set(),
                )

            worker.stage = "Verify"
            worker.progress_pct = 85.0
            await self.emit_state()
            ver = await loop.run_in_executor(
                None, verify_converted_media, src_local, dst_local, media_type, None, orig_probe
            )
            if not ver.ok:
                raise RuntimeError(f"Verification failed: {ver.reason}")

            new_size = dst_local.stat().st_size
            savings_pct = ((orig_size - new_size) / orig_size * 100.0) if orig_size > 0 else 0.0
            larger_or_equal = new_size >= orig_size
            below_min_pct = cfg.performance.min_savings_percent > 0 and savings_pct < cfg.performance.min_savings_percent
            if larger_or_equal or below_min_pct:
                if larger_or_equal:
                    diff_pct = ((new_size - orig_size) / orig_size * 100.0) if orig_size > 0 else 0.0
                    reason_msg = (
                        f"Skipped (converted file is {diff_pct:.1f}% larger than original — kept original)"
                        if new_size > orig_size
                        else "Skipped (converted file is not smaller than original — kept original)"
                    )
                else:
                    reason_msg = f"Skipped (minimal savings: {savings_pct:.1f}% < {cfg.performance.min_savings_percent}%)"
                self.state.processed += 1
                self.state.skipped += 1
                self._mark_worker_outcome(
                    worker,
                    status="skipped",
                    filename=filename,
                    action_type=f"{media_type}_convert",
                    original_path=rel_path,
                    original_size=orig_size,
                    new_size=new_size,
                    reason=reason_msg,
                    user_or_share=ext_cfg.name,
                )
                self.db.record_asset(
                    {
                        "job_id": job_id,
                        "mode": "external",
                        "action_type": f"{media_type}_convert",
                        "user_or_share": ext_cfg.name,
                        "profile_id": profile.id,
                        "settings_sig": compute_action_settings_signature(
                            f"{media_type}_convert", profile, cfg.performance.min_savings_percent
                        ),
                        "original_path": rel_path,
                        "original_size": orig_size,
                        "new_size": new_size,
                        "bytes_saved": 0,
                        "status": "skipped",
                        "dry_run": False,
                        "error_log": reason_msg,
                    }
                )
                await self.log("info", f"{reason_msg}: {rel_path}")
                return

            new_probe = await loop.run_in_executor(None, probe_media, dst_local)
            new_meta_raw = await loop.run_in_executor(None, get_exiftool().read_metadata, dst_local)
            new_meta_summary = summarize_metadata(new_meta_raw, new_probe)

            worker.stage = "Upload/Write"
            worker.progress_pct = 92.0
            await self.emit_state()
            if out_rel != rel_path and await loop.run_in_executor(None, backend.exists, out_rel):
                raise FileExistsError(f"Destination already exists ({out_rel}) — refusing to overwrite; original preserved")
            moved_same_path_trash = ""
            if out_rel == rel_path and ext_cfg.trash_mode != "direct_delete":
                moved_same_path_trash = await loop.run_in_executor(None, backend.move_to_mirror_trash, rel_path)
            try:
                await loop.run_in_executor(None, backend.write_from_temp, dst_local, out_rel)
            except Exception:
                if moved_same_path_trash:
                    try:
                        await loop.run_in_executor(None, backend.restore_from_mirror_trash, moved_same_path_trash)
                    except Exception:
                        pass
                raise

            worker.stage = "Safe Trash"
            worker.progress_pct = 97.0
            await self.emit_state()
            if out_rel != rel_path:
                # Preserve companion .xmp sidecar if present on external volume/share
                xmp_orig = f"{rel_path}.xmp"
                if await loop.run_in_executor(None, backend.exists, xmp_orig):
                    xmp_local = work_dir / "sidecar.xmp"
                    await loop.run_in_executor(None, backend.copy_to_temp, xmp_orig, xmp_local)
                    await loop.run_in_executor(None, backend.write_from_temp, xmp_local, f"{out_rel}.xmp")
                    if ext_cfg.trash_mode == "direct_delete":
                        await loop.run_in_executor(None, backend.delete_file, xmp_orig)
                    else:
                        await loop.run_in_executor(None, backend.move_to_mirror_trash, xmp_orig)

                if ext_cfg.trash_mode == "direct_delete":
                    await loop.run_in_executor(None, backend.delete_file, rel_path)
                else:
                    await loop.run_in_executor(None, backend.move_to_mirror_trash, rel_path)

            bytes_saved = max(0, orig_size - new_size)
            self.state.processed += 1
            self.state.succeeded += 1
            self.state.bytes_saved += bytes_saved
            self._mark_worker_outcome(
                worker,
                status="success",
                filename=filename,
                action_type=f"{media_type}_convert",
                original_path=rel_path,
                new_path=out_rel,
                original_size=orig_size,
                new_size=new_size,
                bytes_saved=bytes_saved,
                reason=f"Converted to {out_name} (-{savings_pct:.1f}%)",
                user_or_share=ext_cfg.name,
                codec=new_probe.codec_name,
                encoding_fps=float(enc_info.get("encoding_fps", 0.0)),
            )
            self.db.record_asset(
                {
                    "job_id": job_id,
                    "mode": "external",
                    "action_type": f"{media_type}_convert",
                    "user_or_share": ext_cfg.name,
                    "profile_id": profile.id,
                    "original_path": rel_path,
                    "new_path": out_rel,
                    "original_size": orig_size,
                    "new_size": new_size,
                    "bytes_saved": bytes_saved,
                    "hdr_flag": orig_probe.is_hdr,
                    "hdr_format": orig_probe.hdr_format,
                    "codec": new_probe.codec_name,
                    "encoder": enc_info.get("encoder") or enc_info.get("engine", ""),
                    "encoding_fps": enc_info.get("encoding_fps", 0.0),
                    "original_meta": orig_meta_summary,
                    "new_meta": new_meta_summary,
                    "status": "success",
                    "dry_run": False,
                }
            )
            await self.log("info", f"Converted {rel_path} -> {out_rel} (saved {bytes_saved} B, {savings_pct:.1f}%)")

    async def _send_webhook(self, cfg: RootConfig, status: str, error: str = "") -> None:
        notif = cfg.notifications
        if not notif.webhook_enabled or not notif.webhook_url:
            return
        if status == "failed" and not notif.notify_on_error:
            return
        if status == "completed" and not notif.notify_on_complete:
            return
        await send_webhook_notification(
            notif.webhook_url,
            {
                "status": status,
                "job_id": self.state.job_id,
                "mode": self.state.mode,
                "profile_id": self.state.profile_id,
                "dry_run": self.state.dry_run,
                "succeeded": self.state.succeeded,
                "skipped": self.state.skipped,
                "failed": self.state.failed,
                "bytes_saved": self.state.bytes_saved,
                "error": error,
            },
            raise_on_error=False,
        )

    async def undo_job(self, cfg: RootConfig, job_id: str) -> dict[str, Any]:
        """One-click Job-Level Rollback: restore originals and trash/remove converted replacements."""
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError(f"Job {job_id} not found")
        if job.get("undone"):
            raise ValueError(f"Job {job_id} has already been undone")
        if job.get("dry_run"):
            raise ValueError("Dry-Run jobs make no modifications and cannot be undone")

        records = self.db.get_job_assets(job_id, only_succeeded=True)
        restored_count = 0
        errors: list[str] = []

        if job["mode"] == "internal":
            for rec in records:
                pair = cfg.find_user_by_name(rec.get("user_or_share", ""))
                if not pair:
                    errors.append(f"User {rec.get('user_or_share')} missing in config")
                    continue
                _inst, user = pair
                client = ImmichClient(user.server_url, user.api_key)
                try:
                    if rec.get("original_id"):
                        await client.restore_from_trash([rec["original_id"]])
                    if rec["action_type"] == "live_photo_strip" and rec.get("new_id") and rec.get("original_id"):
                        await client.update_asset(rec["new_id"], {"livePhotoVideoId": rec["original_id"]})
                    elif rec.get("new_id") and rec["new_id"] != rec.get("original_id"):
                        await client.trash_assets([rec["new_id"]])
                    restored_count += 1
                except Exception as exc:
                    errors.append(f"{rec.get('original_path')}: {exc}")
        else:
            ext_by_name = {e.name: e for e in cfg.external_sources}
            for rec in records:
                ext_cfg = ext_by_name.get(rec.get("user_or_share", ""))
                if not ext_cfg:
                    errors.append(f"External source {rec.get('user_or_share')} missing in config")
                    continue
                backend = get_storage_backend(ext_cfg)
                try:
                    orig_rel = rec.get("original_path", "")
                    new_rel = rec.get("new_path", "")
                    if new_rel and new_rel not in ("(deleted)",) and not new_rel.startswith("_ImmichSlim_Trash"):
                        if backend.exists(new_rel):
                            backend.move_to_mirror_trash(new_rel, trash_folder="_ImmichSlim_Trash/_Undo_Converted")
                    if orig_rel:
                        backend.restore_from_mirror_trash(orig_rel)
                    restored_count += 1
                except Exception as exc:
                    errors.append(f"{rec.get('original_path')}: {exc}")

        self.db.mark_job_undone(job_id)
        await self.log("info", f"Undid job {job_id}: restored {restored_count} items")
        return {"ok": True, "job_id": job_id, "restored_count": restored_count, "errors": errors}
