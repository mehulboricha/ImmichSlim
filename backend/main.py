"""FastAPI server for ImmichSlim Web GUI, REST API, and real-time WebSocket streaming."""

from __future__ import annotations

import asyncio
import copy
import hmac
import json
import logging
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.auth import (
    SESSION_COOKIE_NAME,
    LoginRateLimiter,
    create_session_token,
    hash_password,
    verify_password,
    verify_session_token,
)
from backend.config import (
    PROJECT_ROOT,
    ConfigManager,
    ConversionProfile,
    ExternalSourceConfig,
    ImmichInstanceConfig,
    ImmichUserConfig,
    LoadGuardConfig,
    RootConfig,
    build_output_filename,
    mask_config,
    merge_masked_secrets,
    resolve_admin_immich_credentials,
)
from backend.database import Database
from backend.external_source import (
    browse_smb_directory,
    browse_volume_directory,
    get_storage_backend,
    pick_macos_folder,
)
from backend.immich_client import ImmichClient
from backend.load_guard import LoadGuard, get_local_host_load
from backend.media_engine import (
    benchmark_video_sample,
    convert_photo,
    convert_video,
    generate_visual_comparison,
    get_exiftool,
    probe_media,
)
from backend.pipeline import PipelineManager, send_webhook_notification
from backend.power_guard import get_battery_status
from backend.preflight import check_preflight
from backend.scan_manager import ScanManager
from backend.scheduler import generate_schedule_snippets
from backend.temp_manager import TempManager

logger = logging.getLogger("immichslim.api")


class AppRuntime:
    def __init__(self) -> None:
        self.cfg_mgr = ConfigManager()
        cfg = self.cfg_mgr.load()
        self.db = Database(cfg.app.db_path)
        self.temp_mgr = TempManager(cfg.app.temp_dir)
        self.load_guard = LoadGuard(db=self.db)
        self.pipeline = PipelineManager(self.db, self.temp_mgr, self.load_guard)
        self.scan_mgr = ScanManager(
            emit_cb=lambda msg: self.pipeline._broadcast(msg["type"], msg["data"]),
            db=self.db,
        )
        self._load_task: asyncio.Task[None] | None = None


runtime: AppRuntime | None = None


def get_runtime() -> AppRuntime:
    global runtime
    if runtime is None:
        runtime = AppRuntime()
    return runtime


async def _poll_all_load_guards(rt: AppRuntime, cfg: RootConfig) -> None:
    enabled_insts = [inst for inst in cfg.immich_instances if inst.enabled]
    standalone_exts = [
        ext for ext in cfg.external_sources if ext.enabled and not ext.immich_instance_id and ext.load_guard.enabled
    ]
    if enabled_insts or standalone_exts:
        primary_inst, primary_lg = cfg.get_primary_load_guard()
        active_ids = {inst.id for inst in enabled_insts} | {ext.id for ext in standalone_exts}
        for stale_id in [k for k in list(rt.load_guard.instance_readings) if k not in active_ids]:
            rt.load_guard.instance_readings.pop(stale_id, None)
        tasks = [
            rt.load_guard.probe_instance(
                inst.id,
                inst.name,
                inst.load_guard,
                update_primary=bool(primary_inst and inst.id == primary_inst.id),
                record_db=bool(primary_inst and inst.id == primary_inst.id),
            )
            for inst in enabled_insts
        ]
        for idx, ext in enumerate(standalone_exts):
            is_prim = not enabled_insts and idx == 0
            tasks.append(
                rt.load_guard.probe_instance(
                    ext.id,
                    f"External: {ext.name}",
                    ext.load_guard,
                    update_primary=is_prim,
                    record_db=is_prim,
                )
            )
        await asyncio.gather(*tasks)
    elif cfg.load_guard.enabled:
        await rt.load_guard.probe(cfg.load_guard)


async def _background_load_poller(rt: AppRuntime) -> None:
    while True:
        try:
            cfg = rt.cfg_mgr.get()
            await _poll_all_load_guards(rt, cfg)
            await rt.pipeline.emit_state()
            intervals = [
                inst.load_guard.poll_interval_sec
                for inst in cfg.immich_instances
                if inst.enabled and inst.load_guard.enabled
            ] + [
                ext.load_guard.poll_interval_sec
                for ext in cfg.external_sources
                if ext.enabled and not ext.immich_instance_id and ext.load_guard.enabled
            ]
            interval = min(intervals) if intervals else cfg.load_guard.poll_interval_sec
            await asyncio.sleep(max(3, interval))
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    rt = get_runtime()
    # Automatic lifecycle cleanup on server startup + recover stale jobs
    rt.temp_mgr.startup_sweep()
    rt.db.mark_stale_jobs_interrupted()
    rt._load_task = asyncio.create_task(_background_load_poller(rt))
    try:
        yield
    finally:
        if rt._load_task:
            rt._load_task.cancel()
        await rt.scan_mgr.shutdown()
        # Automatic lifecycle cleanup on server shutdown
        rt.temp_mgr.shutdown_wipe()
        get_exiftool().shutdown()
        rt.db.close()


app = FastAPI(
    title="ImmichSlim",
    version="1.2.0",
    description="High-Performance Multi-User Immich Media Optimizer & Archiver",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _extract_token_from_headers_or_cookie(headers: Any, cookies: dict[str, str]) -> str | None:
    auth_hdr = headers.get("authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return cookies.get(SESSION_COOKIE_NAME)


def _is_request_authenticated(request_headers: Any, cookies: dict[str, str]) -> bool:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    if not cfg.auth.enabled:
        return True
    token = _extract_token_from_headers_or_cookie(request_headers, cookies)
    payload = verify_session_token(token, cfg.auth.session_secret)
    return payload is not None and payload.get("sub") == cfg.auth.username


_LOGIN_LIMITER = LoginRateLimiter(max_attempts=5)


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").lower()
    return request.url.scheme == "https" or proto == "https"


def _validate_csrf_origin(request: Request) -> bool:
    """Validate Origin/Referer matches Host on state-mutating cookie-authenticated requests."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return True
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return True
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    host_hdr = (request.headers.get("host") or "").split(":")[0].lower()
    if not host_hdr:
        return True
    parsed = urlparse(origin)
    origin_host = (parsed.hostname or "").lower()
    return not origin_host or origin_host == host_hdr


@app.middleware("http")
async def auth_middleware(request: Request, call_next: Any) -> Response:
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/"):
        return await call_next(request)
    if path in ("/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"):
        return await call_next(request)
    if not _is_request_authenticated(request.headers, request.cookies):
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})
    if not _validate_csrf_origin(request):
        return JSONResponse(status_code=403, content={"detail": "CSRF origin mismatch"})
    return await call_next(request)


class FilenamePreviewRequest(BaseModel):
    filename: str
    media_type: str = "video"
    profile_id: str | None = None
    profile: ConversionProfile | None = None


class StartJobRequest(BaseModel):
    mode: str  # "internal" or "external"
    items: list[dict[str, Any]]
    profile_id: str | None = None
    dry_run: bool | None = None
    strip_live_only: bool = False
    trigger_external_scan: bool = False
    source_name: str = ""


class RestoreTrashRequest(BaseModel):
    user_id: str
    asset_ids: list[str]


class InternalTrashEmptyRequest(BaseModel):
    instance_id: str = "all"
    user_id: str = "all"


class ScanStartRequest(BaseModel):
    instance_id: str = "all"
    user_id: str = "all"
    source_id: str = "all"
    media_filter: str = "all"
    global_age_days: int | None = None
    live_age_mode: str | None = None
    live_custom_days: int | None = None
    profile_id: str | None = None
    include_previously_skipped: bool = False


class RetryFailedRequest(BaseModel):
    history_ids: list[int] | None = None
    dry_run: bool = False


class ExternalTrashRestoreRequest(BaseModel):
    source_id: str
    rel_paths: list[str]


class ExternalTrashPurgeRequest(BaseModel):
    source_id: str
    older_than_days: int | None = None


class ExternalTrashDeleteRequest(BaseModel):
    source_id: str
    rel_paths: list[str]


class DuplicateTrashItem(BaseModel):
    source_id: str
    rel_path: str
    duplicate_output_path: str = ""


class ExternalTrashDuplicatesRequest(BaseModel):
    items: list[DuplicateTrashItem]


class NotificationTestRequest(BaseModel):
    webhook_url: str = ""


class DuplicateScanStartRequest(BaseModel):
    source_keys: list[str] = Field(default_factory=list)
    match_mode: str = "metadata"  # metadata | exact | smart
    match_same_name_size: bool = True
    match_optimized_suffix: bool = True
    match_diff_extension: bool = False
    scope: str = "all"  # all | same_source | cross_source
    include_immich_external: bool = False


class DuplicateVerifyGroupRequest(BaseModel):
    group_id: str = ""
    group: dict[str, Any] | None = None


class DuplicateTrashRequest(BaseModel):
    selections: list[dict[str, Any]]
    groups: list[dict[str, Any]] | None = None
    rescue_metadata: bool = True
    allow_delete_all: bool = False


class VisualPreviewRequest(BaseModel):
    mode: str  # "internal" | "external"
    item_id: str
    media_type: str = "photo"
    user_id: str = ""
    source_id: str = ""
    filename: str = "sample.jpg"
    profile_id: str | None = None


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangeCredentialsRequest(BaseModel):
    current_password: str
    new_username: str | None = None
    new_password: str | None = None


@app.get("/api/auth/status")
def auth_status(request: Request) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    authed = _is_request_authenticated(request.headers, request.cookies)
    return {
        "auth_enabled": cfg.auth.enabled,
        "authenticated": authed,
        "username": cfg.auth.username if authed else "",
        "is_default_password": cfg.auth.is_default_password if authed else False,
    }


@app.post("/api/auth/login")
def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    client_ip = (request.client.host if request.client else "") or "local"
    allowed, retry_after = _LOGIN_LIMITER.check_allowed(client_ip, req.username.strip())
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed login attempts. Try again in {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )
    user_ok = hmac.compare_digest(req.username.strip(), cfg.auth.username)
    pass_ok = verify_password(req.password, cfg.auth.password_hash)
    if not (user_ok and pass_ok):
        _LOGIN_LIMITER.record_failure(client_ip, req.username.strip())
        raise HTTPException(status_code=401, detail="Invalid username or password")

    _LOGIN_LIMITER.record_success(client_ip, req.username.strip())
    token = create_session_token(
        cfg.auth.username, cfg.auth.session_secret, ttl_hours=cfg.auth.session_ttl_hours
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        max_age=cfg.auth.session_ttl_hours * 3600,
        path="/",
    )
    return {
        "ok": True,
        "username": cfg.auth.username,
        "is_default_password": cfg.auth.is_default_password,
    }


@app.post("/api/auth/logout")
def auth_logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/auth/change-credentials")
def auth_change_credentials(
    req: ChangeCredentialsRequest, request: Request, response: Response
) -> dict[str, Any]:
    rt = get_runtime()
    cfg = copy.deepcopy(rt.cfg_mgr.get())
    if not verify_password(req.current_password, cfg.auth.password_hash):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    if req.new_username is not None and req.new_username.strip():
        cfg.auth.username = req.new_username.strip()

    if req.new_password is not None and req.new_password != "":
        if len(req.new_password) < 4:
            raise HTTPException(status_code=400, detail="New password must be at least 4 characters")
        cfg.auth.password_hash = hash_password(req.new_password)
        cfg.auth.is_default_password = req.new_password == "ImmichSlim"

    saved = rt.cfg_mgr.save(cfg)
    token = create_session_token(
        saved.auth.username, saved.auth.session_secret, ttl_hours=saved.auth.session_ttl_hours
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        max_age=saved.auth.session_ttl_hours * 3600,
        path="/",
    )
    return {
        "ok": True,
        "username": saved.auth.username,
        "is_default_password": saved.auth.is_default_password,
    }


@app.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    rt = get_runtime()
    if not _is_request_authenticated(request.headers, request.cookies):
        return {"status": "ok"}
    return {
        "status": "ok",
        "temp": rt.temp_mgr.get_stats(),
        "load": rt.load_guard.latest.to_dict(),
        "pipeline_running": rt.pipeline.state.running,
    }


@app.get("/api/preflight")
def preflight() -> dict[str, Any]:
    rt = get_runtime()
    return check_preflight(rt.temp_mgr.temp_dir)


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    return {
        "config": mask_config(cfg),
        "profiles": [p.model_dump() for p in cfg.all_profiles()],
    }


@app.put("/api/config")
def update_config(payload: RootConfig) -> dict[str, Any]:
    rt = get_runtime()
    saved = rt.cfg_mgr.save(payload)
    return {
        "config": mask_config(saved),
        "profiles": [p.model_dump() for p in saved.all_profiles()],
    }


@app.get("/api/profiles")
def list_profiles() -> list[dict[str, Any]]:
    rt = get_runtime()
    return [p.model_dump() for p in rt.cfg_mgr.get().all_profiles()]


@app.post("/api/profiles")
def save_custom_profile(profile: ConversionProfile) -> dict[str, Any]:
    rt = get_runtime()
    cfg = copy.deepcopy(rt.cfg_mgr.get())
    profile.builtin = False
    cfg.custom_profiles = [p for p in cfg.custom_profiles if p.id != profile.id]
    cfg.custom_profiles.append(profile)
    rt.cfg_mgr.save(cfg)
    return {"ok": True, "profile": profile.model_dump()}


@app.delete("/api/profiles/{profile_id}")
def delete_custom_profile(profile_id: str) -> dict[str, Any]:
    rt = get_runtime()
    cfg = copy.deepcopy(rt.cfg_mgr.get())
    before = len(cfg.custom_profiles)
    cfg.custom_profiles = [p for p in cfg.custom_profiles if p.id != profile_id]
    if len(cfg.custom_profiles) == before:
        raise HTTPException(status_code=404, detail="Custom profile not found or is built-in")
    if cfg.app.active_profile_id == profile_id:
        cfg.app.active_profile_id = "immichslim_default"
    rt.cfg_mgr.save(cfg)
    return {"ok": True}


@app.post("/api/profiles/preview-filename")
def preview_filename(req: FilenamePreviewRequest) -> dict[str, str]:
    rt = get_runtime()
    prof = req.profile or rt.cfg_mgr.get().get_profile(req.profile_id)
    media = "video" if req.media_type == "video" else "photo"
    return {"output_filename": build_output_filename(req.filename, media, prof)}


@app.get("/api/temp/stats")
def temp_stats() -> dict[str, Any]:
    return get_runtime().temp_mgr.get_stats()


@app.post("/api/temp/clean")
def temp_clean() -> dict[str, Any]:
    rt = get_runtime()
    if rt.pipeline.state.running:
        raise HTTPException(status_code=409, detail="Cannot wipe .temp while a batch is actively running")
    removed = rt.temp_mgr.wipe()
    return {"removed_bytes": removed, "stats": rt.temp_mgr.get_stats()}


@app.get("/api/load/status")
async def load_status() -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    await _poll_all_load_guards(rt, cfg)
    _primary_inst, primary_lg = cfg.get_primary_load_guard()
    return {
        "reading": rt.load_guard.latest.to_dict(),
        "mac_load": get_local_host_load(),
        "threshold": primary_lg.max_load_threshold,
        "instances": list(rt.load_guard.instance_readings.values()),
        "samples": rt.db.get_recent_load_samples(120),
    }


@app.post("/api/load/test")
async def test_load_guard(body: dict[str, Any]) -> dict[str, Any]:
    rt = get_runtime()
    root_cfg = rt.cfg_mgr.get()
    instance_id = body.get("instance_id")
    raw_instance = body.get("instance")
    ext_source_id = body.get("external_source_id")
    raw_ext = body.get("external_source")
    raw_lg = body.get("load_guard") if "load_guard" in body else body

    target_inst: ImmichInstanceConfig | None = None
    target_ext: ExternalSourceConfig | None = None
    if raw_instance:
        draft_inst = ImmichInstanceConfig.model_validate(raw_instance)
        merged_tmp = merge_masked_secrets(RootConfig(immich_instances=[draft_inst]), root_cfg)
        target_inst = merged_tmp.immich_instances[0]
        lg_cfg = target_inst.load_guard
    elif raw_ext:
        draft_ext = ExternalSourceConfig.model_validate(raw_ext)
        merged_tmp = merge_masked_secrets(RootConfig(external_sources=[draft_ext]), root_cfg)
        target_ext = merged_tmp.external_sources[0]
        lg_cfg = target_ext.load_guard
    else:
        lg_cfg = LoadGuardConfig.model_validate(raw_lg)
        if instance_id:
            target_inst = root_cfg.get_instance(str(instance_id))
            existing_lg = target_inst.load_guard if target_inst else root_cfg.load_guard
        elif ext_source_id:
            target_ext = next((e for e in root_cfg.external_sources if e.id == str(ext_source_id)), None)
            existing_lg = target_ext.load_guard if target_ext else root_cfg.load_guard
        else:
            existing_lg = root_cfg.load_guard
        if lg_cfg.ssh_password.startswith("••••"):
            lg_cfg.ssh_password = existing_lg.ssh_password

    if target_inst is not None:
        reading = await rt.load_guard.probe_instance(
            target_inst.id, target_inst.name, lg_cfg, update_primary=False, record_db=False
        )
    elif target_ext is not None:
        reading = await rt.load_guard.probe_instance(
            target_ext.id, f"External: {target_ext.name}", lg_cfg, update_primary=False, record_db=False
        )
    else:
        reading = await rt.load_guard.probe(lg_cfg, record_db=False)
    out = reading.to_dict()

    if lg_cfg.check_immich_jobs:
        creds = resolve_admin_immich_credentials(root_cfg, instance=target_inst, external_source=target_ext)
        if not creds:
            out["immich_queue_status"] = (
                "No enabled Admin user configured in this Immich Instance"
                if target_inst is not None
                else "No Immich Admin API credentials configured"
            )
        else:
            url, key, label = creds
            try:
                client = ImmichClient(url, key)
                me = await client.test_connection()
                if not me.get("is_admin"):
                    out["immich_queue_status"] = (
                        f"{label} is a Standard User (isAdmin=false) on Immich — /api/jobs requires an Admin API key"
                    )
                else:
                    q_count = await client.get_queued_job_count()
                    out["immich_queue_status"] = f"OK via {label} (Admin verified, {q_count} queued jobs)"
            except Exception as exc:
                out["immich_queue_status"] = f"Failed via {label}: {exc}"
    return out


@app.get("/api/load/samples")
def get_load_samples(limit: int = 120) -> list[dict[str, Any]]:
    return get_runtime().db.get_recent_load_samples(limit)


@app.get("/api/dashboard/stats")
def dashboard_stats() -> dict[str, Any]:
    rt = get_runtime()
    stats = rt.db.get_dashboard_stats()
    stats["temp"] = rt.temp_mgr.get_stats()
    stats["jobs"] = rt.db.list_jobs(10)
    return stats


@app.post("/api/internal/users/test")
async def test_immich_user(user: ImmichUserConfig) -> dict[str, Any]:
    rt = get_runtime()
    cfg_curr = rt.cfg_mgr.get()
    if user.api_key.startswith("••••"):
        found = cfg_curr.find_user(user.id)
        if found:
            user.api_key = found[1].api_key
    server_url = user.server_url.strip()
    if not server_url and user.instance_id:
        inst = cfg_curr.get_instance(user.instance_id)
        if inst:
            server_url = inst.server_url.strip()
    if not server_url:
        raise HTTPException(status_code=400, detail="Immich Instance Server URL is required")

    client = ImmichClient(server_url, user.api_key)
    try:
        res = await client.test_connection()
        actual_is_admin = bool(res.get("is_admin", False))
        detected_type = "admin" if actual_is_admin else "standard"
        role_mismatch = user.user_type != detected_type
        # Persist detected is_admin & verified user_type if this user is already saved in config
        cfg = copy.deepcopy(cfg_curr)
        saved_match = cfg.find_user(user.id)
        if saved_match:
            saved_inst = cfg.get_instance(saved_match[0].id)
            if saved_inst:
                for saved_u in saved_inst.users:
                    if saved_u.id == user.id:
                        saved_u.is_admin = actual_is_admin
                        saved_u.user_type = detected_type
                        rt.cfg_mgr.save(cfg)
                        break
        return {**res, "user_type": detected_type, "role_mismatch": role_mismatch}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/scan/status")
def scan_status() -> dict[str, Any]:
    return get_runtime().scan_mgr.get_all_states()


@app.post("/api/scan/cancel/{mode}")
async def cancel_scan(mode: str) -> dict[str, Any]:
    if mode not in ("internal", "external", "duplicates"):
        raise HTTPException(status_code=400, detail="Scan mode must be internal, external, or duplicates")
    cancelled = await get_runtime().scan_mgr.cancel(mode)
    return {"ok": True, "cancelled": cancelled, "scans": get_runtime().scan_mgr.get_all_states()}


@app.post("/api/internal/scan/start")
async def start_internal_scan(req: ScanStartRequest) -> dict[str, Any]:
    rt = get_runtime()
    started, state = await rt.scan_mgr.start_internal(
        rt.cfg_mgr.get(),
        instance_id=req.instance_id,
        user_id=req.user_id,
        media_filter=req.media_filter,
        global_age_days=req.global_age_days,
        live_age_mode=req.live_age_mode,
        live_custom_days=req.live_custom_days,
        profile_id=req.profile_id,
        include_previously_skipped=req.include_previously_skipped,
    )
    return {"ok": True, "started": started, "scan": state.to_dict()}


@app.get("/api/internal/scan")
async def scan_internal(
    instance_id: str = "all",
    user_id: str = "all",
    media_filter: str = "all",
    global_age_days: int | None = None,
    live_age_mode: str | None = None,
    live_custom_days: int | None = None,
    profile_id: str | None = None,
    include_previously_skipped: bool = False,
) -> dict[str, Any]:
    rt = get_runtime()
    return await rt.scan_mgr.run_internal_sync(
        rt.cfg_mgr.get(),
        instance_id=instance_id,
        user_id=user_id,
        media_filter=media_filter,
        global_age_days=global_age_days,
        live_age_mode=live_age_mode,
        live_custom_days=live_custom_days,
        profile_id=profile_id,
        include_previously_skipped=include_previously_skipped,
    )


@app.get("/api/internal/trash")
async def list_internal_trash(
    instance_id: str = "all",
    user_id: str = "all",
) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for inst, u in cfg.iter_immich_users():
        if instance_id != "all" and inst.id != instance_id:
            continue
        if user_id != "all" and u.id != user_id:
            continue
        try:
            trashed = await ImmichClient(u.server_url, u.api_key).list_trashed_assets()
            for a in trashed:
                exif = a.get("exifInfo") or {}
                items.append(
                    {
                        "id": a.get("id", ""),
                        "user_id": u.id,
                        "user_name": u.name,
                        "instance_id": inst.id,
                        "instance_name": inst.name,
                        "filename": a.get("originalFileName") or (a.get("originalPath") or "").split("/")[-1],
                        "original_path": a.get("originalPath") or "",
                        "media_type": "video" if str(a.get("type", "")).upper() == "VIDEO" else "photo",
                        "size_bytes": int(exif.get("fileSizeInByte") or 0),
                        "trashed_at": a.get("deletedAt") or a.get("updatedAt") or "",
                        "file_created_at": a.get("fileCreatedAt") or "",
                        "is_live_photo": bool(a.get("livePhotoVideoId")),
                        "is_favorite": bool(a.get("isFavorite")),
                    }
                )
        except Exception as exc:
            errors.append({"user": f"{inst.name} · {u.name}", "error": str(exc)})
    total_bytes = sum(int(i.get("size_bytes", 0)) for i in items)
    return {"items": items, "count": len(items), "total_bytes": total_bytes, "errors": errors}


@app.post("/api/internal/trash/delete")
async def delete_internal_trash(req: RestoreTrashRequest) -> dict[str, Any]:
    rt = get_runtime()
    found = rt.cfg_mgr.get().find_user(req.user_id)
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    _inst, user = found
    client = ImmichClient(user.server_url, user.api_key)
    try:
        await client.permanently_delete_assets(req.asset_ids)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "deleted": len(req.asset_ids)}


@app.post("/api/internal/trash/empty")
async def empty_internal_trash(req: InternalTrashEmptyRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    emptied_users: list[str] = []
    errors: list[dict[str, str]] = []
    for inst, u in cfg.iter_immich_users():
        if req.instance_id != "all" and inst.id != req.instance_id:
            continue
        if req.user_id != "all" and u.id != req.user_id:
            continue
        try:
            await ImmichClient(u.server_url, u.api_key).empty_trash()
            emptied_users.append(f"{inst.name} · {u.name}")
        except Exception as exc:
            errors.append({"user": f"{inst.name} · {u.name}", "error": str(exc)})
    return {"ok": len(errors) == 0, "emptied_users": emptied_users, "errors": errors}


@app.get("/api/internal/thumbnail/{user_id}/{asset_id}")
async def proxy_thumbnail(user_id: str, asset_id: str) -> Response:
    rt = get_runtime()
    found = rt.cfg_mgr.get().find_user(user_id)
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    _inst, user = found
    try:
        client = ImmichClient(user.server_url, user.api_key)
        content, ctype = await client.fetch_thumbnail(asset_id)
        return Response(content=content, media_type=ctype)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/internal/restore-trash")
async def restore_from_trash(req: RestoreTrashRequest) -> dict[str, Any]:
    rt = get_runtime()
    found = rt.cfg_mgr.get().find_user(req.user_id)
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    _inst, user = found
    client = ImmichClient(user.server_url, user.api_key)
    await client.restore_from_trash(req.asset_ids)
    return {"ok": True, "restored": len(req.asset_ids)}


@app.post("/api/external/test")
def test_external_source(source: ExternalSourceConfig) -> dict[str, Any]:
    rt = get_runtime()
    if source.smb_password.startswith("••••") or source.immich_admin_api_key.startswith("••••"):
        for prev in rt.cfg_mgr.get().external_sources:
            if prev.id == source.id:
                if source.smb_password.startswith("••••"):
                    source.smb_password = prev.smb_password
                if source.immich_admin_api_key.startswith("••••"):
                    source.immich_admin_api_key = prev.immich_admin_api_key
    try:
        backend = get_storage_backend(source)
        info = backend.test_connection()
        tree = backend.list_tree(max_depth=2)
        return {**info, "tree": tree}
    except Exception as exc:
        logger.warning("External test failed (%s): %s", source.source_type, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ExternalBrowseRequest(BaseModel):
    source_type: str = "smb"
    source_id: str = ""
    smb_host: str = ""
    smb_port: int = 445
    smb_username: str = ""
    smb_password: str = ""
    smb_share: str = ""
    rel_path: str = ""
    volume_path: str = ""


@app.post("/api/external/browse")
def browse_external_location(req: ExternalBrowseRequest) -> dict[str, Any]:
    rt = get_runtime()
    password = req.smb_password
    if password.startswith("••••") and req.source_id:
        prev = next((s for s in rt.cfg_mgr.get().external_sources if s.id == req.source_id), None)
        if prev:
            password = prev.smb_password
    try:
        if req.source_type == "smb":
            return browse_smb_directory(
                host=req.smb_host,
                port=req.smb_port,
                username=req.smb_username,
                password=password,
                share=req.smb_share,
                rel_path=req.rel_path,
            )
        return browse_volume_directory(path=req.volume_path)
    except Exception as exc:
        logger.warning("External browse failed (%s share=%r): %s", req.source_type, req.smb_share, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/external/pick-folder")
def pick_external_folder() -> dict[str, Any]:
    try:
        return pick_macos_folder()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/external/tree")
def external_tree(source_id: str, rel_path: str = "", depth: int = 2) -> list[dict[str, Any]]:
    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")
    try:
        return get_storage_backend(src).list_tree(rel_path=rel_path, max_depth=depth)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/external/scan/start")
async def start_external_scan(req: ScanStartRequest) -> dict[str, Any]:
    rt = get_runtime()
    started, state = await rt.scan_mgr.start_external(
        rt.cfg_mgr.get(),
        rt.temp_mgr.temp_dir,
        source_id=req.source_id,
        media_filter=req.media_filter,
        global_age_days=req.global_age_days,
        live_age_mode=req.live_age_mode,
        live_custom_days=req.live_custom_days,
        profile_id=req.profile_id,
        include_previously_skipped=req.include_previously_skipped,
    )
    return {"ok": True, "started": started, "scan": state.to_dict()}


@app.get("/api/external/scan")
async def scan_external(
    source_id: str = "all",
    media_filter: str = "all",
    global_age_days: int | None = None,
    live_age_mode: str | None = None,
    live_custom_days: int | None = None,
    profile_id: str | None = None,
    include_previously_skipped: bool = False,
) -> dict[str, Any]:
    rt = get_runtime()
    return await rt.scan_mgr.run_external_sync(
        rt.cfg_mgr.get(),
        rt.temp_mgr.temp_dir,
        source_id=source_id,
        media_filter=media_filter,
        global_age_days=global_age_days,
        live_age_mode=live_age_mode,
        live_custom_days=live_custom_days,
        profile_id=profile_id,
        include_previously_skipped=include_previously_skipped,
    )


@app.post("/api/jobs/start")
async def start_job(req: StartJobRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    use_inst_prof = not req.profile_id or req.profile_id == "__instance__"
    prof = cfg.get_profile(None if use_inst_prof else req.profile_id)
    dry_run = cfg.app.dry_run if req.dry_run is None else req.dry_run
    try:
        job_id = await rt.pipeline.start_batch(
            cfg=cfg,
            mode=req.mode,
            items=req.items,
            profile=prof,
            dry_run=dry_run,
            strip_live_only=req.strip_live_only,
            trigger_external_scan=req.trigger_external_scan,
            source_name=req.source_name,
            use_instance_profiles=use_inst_prof,
        )
        return {"ok": True, "job_id": job_id}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/jobs/status")
def job_status() -> dict[str, Any]:
    rt = get_runtime()
    data = rt.pipeline.state.to_dict()
    data["temp"] = rt.temp_mgr.get_stats()
    data["load"] = rt.load_guard.latest.to_dict()
    data["mac_load"] = get_local_host_load()
    data["instance_loads"] = list(rt.load_guard.instance_readings.values())
    return data


@app.post("/api/jobs/pause")
def pause_job() -> dict[str, Any]:
    get_runtime().pipeline.pause()
    return {"ok": True}


@app.post("/api/jobs/resume")
def resume_job() -> dict[str, Any]:
    get_runtime().pipeline.resume()
    return {"ok": True}


@app.post("/api/jobs/stop")
def stop_job() -> dict[str, Any]:
    get_runtime().pipeline.stop()
    return {"ok": True}


@app.get("/api/power/status")
def power_status() -> dict[str, Any]:
    return get_battery_status()


@app.get("/api/external/thumbnail")
async def external_thumbnail(source_id: str, rel_path: str) -> Response:
    """Serve a compact JPEG preview thumbnail for an external image/video without leaving scratch files."""
    import io
    import subprocess

    from PIL import Image, ImageOps

    from backend.config import PHOTO_EXTENSIONS, VIDEO_EXTENSIONS
    from backend.external_source import VolumeBackend

    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")

    ext = Path(rel_path).suffix.lower()
    if ext not in PHOTO_EXTENSIONS and ext not in VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported preview format")

    loop = asyncio.get_running_loop()
    backend = get_storage_backend(src)

    def _render_sync() -> bytes:
        with rt.temp_mgr.asset_scope(f"thumb_{source_id[:8]}") as work_dir:
            if isinstance(backend, VolumeBackend):
                src_file = backend._resolve_rel(rel_path)
            else:
                src_file = work_dir / Path(rel_path).name
                backend.copy_to_temp(rel_path, src_file)

            if ext in PHOTO_EXTENSIONS:
                with Image.open(src_file) as im:
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((360, 360), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, format="JPEG", quality=80)
                    return buf.getvalue()

            out_jpg = work_dir / "frame.jpg"
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-ss",
                    "0",
                    "-i",
                    str(src_file),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=360:-1",
                    "-q:v",
                    "5",
                    str(out_jpg),
                ],
                capture_output=True,
                timeout=20,
            )
            if proc.returncode != 0 or not out_jpg.exists():
                raise RuntimeError("Video frame preview unavailable")
            return out_jpg.read_bytes()

    try:
        jpeg_bytes = await loop.run_in_executor(None, _render_sync)
        return Response(content=jpeg_bytes, media_type="image/jpeg")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/duplicates/scan/start")
async def start_duplicate_scan(req: DuplicateScanStartRequest) -> dict[str, Any]:
    rt = get_runtime()
    mode = req.match_mode if req.match_mode in ("metadata", "exact", "smart") else "metadata"
    started, state = await rt.scan_mgr.start_duplicates(
        rt.cfg_mgr.get(),
        rt.temp_mgr.temp_dir,
        source_keys=req.source_keys,
        match_mode=mode,
        match_same_name_size=req.match_same_name_size,
        match_optimized_suffix=req.match_optimized_suffix,
        match_diff_extension=req.match_diff_extension,
        scope=req.scope if req.scope in ("all", "same_source", "cross_source") else "all",
        include_immich_external=req.include_immich_external,
    )
    return {"ok": True, "started": started, "scan": state.to_dict()}


@app.post("/api/duplicates/verify-group")
async def verify_duplicate_group(req: DuplicateVerifyGroupRequest) -> dict[str, Any]:
    from backend.duplicates import verify_duplicate_group_sha1

    rt = get_runtime()
    group = req.group
    if group is None and req.group_id:
        group = next(
            (g for g in rt.scan_mgr.states["duplicates"].candidates if g.get("group_id") == req.group_id),
            None,
        )
    if not group:
        raise HTTPException(status_code=404, detail="Duplicate group not found")
    return await verify_duplicate_group_sha1(rt.cfg_mgr.get(), rt.db, group)


@app.post("/api/duplicates/trash")
async def trash_duplicates(req: DuplicateTrashRequest) -> dict[str, Any]:
    from backend.duplicates import trash_duplicate_selections

    rt = get_runtime()
    groups_arg = req.groups if req.groups is not None else rt.scan_mgr.states["duplicates"].candidates
    try:
        res = await trash_duplicate_selections(
            rt.cfg_mgr.get(),
            rt.db,
            req.selections,
            groups=groups_arg,
            rescue_metadata=req.rescue_metadata,
            allow_delete_all=req.allow_delete_all,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if res.get("trashed_uids"):
        await rt.scan_mgr.remove_duplicate_uids(res["trashed_uids"])
    return res


@app.get("/api/external/trash")
def list_external_trash(source_id: str = "all") -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    targets = [
        s for s in cfg.external_sources if (source_id == "all" and s.enabled) or s.id == source_id
    ]
    if source_id != "all" and not targets:
        raise HTTPException(status_code=404, detail="External source not found")
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for src in targets:
        try:
            src_items = get_storage_backend(src).list_mirror_trash()
            for item in src_items:
                items.append({**item, "source_id": src.id, "source_name": src.name})
        except Exception as exc:
            if source_id != "all":
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            errors.append({"source": src.name, "error": str(exc)})
    total_bytes = sum(int(i.get("size_bytes", 0)) for i in items)
    return {
        "source_id": source_id,
        "items": items,
        "count": len(items),
        "total_bytes": total_bytes,
        "errors": errors,
    }


@app.post("/api/external/trash/restore")
def restore_external_trash(req: ExternalTrashRestoreRequest) -> dict[str, Any]:
    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == req.source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")
    backend = get_storage_backend(src)
    restored = [backend.restore_from_mirror_trash(p) for p in req.rel_paths]
    return {"ok": True, "restored": restored}


@app.post("/api/external/trash/delete")
def delete_external_trash(req: ExternalTrashDeleteRequest) -> dict[str, Any]:
    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == req.source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")
    backend = get_storage_backend(src)
    for p in req.rel_paths:
        backend.delete_from_mirror_trash(p)
    return {"ok": True, "deleted": len(req.rel_paths)}


@app.post("/api/external/trash/purge")
def purge_external_trash(req: ExternalTrashPurgeRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    targets = [
        s for s in cfg.external_sources if (req.source_id == "all" and s.enabled) or s.id == req.source_id
    ]
    if req.source_id != "all" and not targets:
        raise HTTPException(status_code=404, detail="External source not found")
    deleted_files = 0
    freed_bytes = 0
    for src in targets:
        res = get_storage_backend(src).purge_mirror_trash(older_than_days=req.older_than_days)
        deleted_files += int(res.get("deleted_files", 0))
        freed_bytes += int(res.get("freed_bytes", 0))
    return {"ok": True, "deleted_files": deleted_files, "freed_bytes": freed_bytes}


@app.post("/api/external/trash-duplicates")
def trash_external_duplicates(req: ExternalTrashDuplicatesRequest) -> dict[str, Any]:
    """Safely move originals to _ImmichSlim_Trash only after confirming their converted duplicate exists."""
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    moved: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    moved_keys: set[tuple[str, str]] = set()
    backends: dict[str, Any] = {}

    for item in req.items:
        src = next((s for s in cfg.external_sources if s.id == item.source_id), None)
        if not src:
            errors.append({"path": item.rel_path, "error": "External source not found"})
            continue
        backend = backends.setdefault(src.id, get_storage_backend(src))
        try:
            if item.duplicate_output_path and not backend.exists(item.duplicate_output_path):
                errors.append(
                    {
                        "path": item.rel_path,
                        "error": f"Converted pair no longer exists ({item.duplicate_output_path}) — refused to trash original",
                    }
                )
                continue
            if not backend.exists(item.rel_path):
                errors.append({"path": item.rel_path, "error": "Original file not found"})
                continue
            trashed_path = backend.move_to_mirror_trash(item.rel_path)
            moved.append({"source_id": src.id, "rel_path": item.rel_path, "trash_path": trashed_path})
            moved_keys.add((src.id, item.rel_path))
        except Exception as exc:
            errors.append({"path": item.rel_path, "error": str(exc)})

    if moved_keys:
        ext_state = rt.scan_mgr.states["external"]
        ext_state.candidates = [
            c
            for c in ext_state.candidates
            if (c.get("source_id", ""), c.get("original_path", "")) not in moved_keys
        ]
        ext_state.recompute_totals()

    return {"ok": len(errors) == 0, "moved": moved, "moved_count": len(moved), "errors": errors}


@app.post("/api/notifications/test")
async def test_notification(req: NotificationTestRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    url = req.webhook_url.strip()
    if not url or "••••" in url:
        url = cfg.notifications.webhook_url
    try:
        return await send_webhook_notification(
            url,
            {"status": "test", "mode": "system", "succeeded": 5, "skipped": 1, "failed": 0, "bytes_saved": 128_000_000},
            raise_on_error=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/jobs")
def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    jobs = get_runtime().db.list_jobs(limit)
    for j in jobs:
        try:
            j["report"] = json.loads(j.get("report_json") or "{}")
        except Exception:
            j["report"] = {}
    return jobs


@app.get("/api/jobs/{job_id}/report")
def get_job_report(job_id: str) -> dict[str, Any]:
    report = get_runtime().db.build_job_report(job_id)
    if not report:
        raise HTTPException(status_code=404, detail="Job not found")
    return report


@app.post("/api/jobs/{job_id}/undo")
async def undo_job(job_id: str) -> dict[str, Any]:
    rt = get_runtime()
    try:
        return await rt.pipeline.undo_job(rt.cfg_mgr.get(), job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/inspector/visual-preview")
async def visual_preview(req: VisualPreviewRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    use_inst_prof = not req.profile_id or req.profile_id == "__instance__"
    prof = cfg.resolve_item_profile(
        req.mode,
        {"user_id": req.user_id, "source_id": req.source_id},
        cfg.get_profile(None if use_inst_prof else req.profile_id),
        use_instance_profiles=use_inst_prof,
    )
    media_type = "video" if req.media_type == "video" else "photo"
    out_name = build_output_filename(req.filename, media_type, prof)

    loop = asyncio.get_running_loop()
    with rt.temp_mgr.asset_scope(f"vis_{req.item_id[:24]}") as work_dir:
        src_local = work_dir / req.filename
        dst_local = work_dir / out_name

        if req.mode == "internal":
            found = cfg.find_user(req.user_id)
            if not found:
                raise HTTPException(status_code=404, detail="User not found")
            _inst, user = found
            client = ImmichClient(user.server_url, user.api_key)
            await client.download_original(req.item_id, src_local)
        else:
            src_cfg = next((s for s in cfg.external_sources if s.id == req.source_id), None)
            if not src_cfg:
                raise HTTPException(status_code=404, detail="External source not found")
            await loop.run_in_executor(None, get_storage_backend(src_cfg).copy_to_temp, req.item_id, src_local)

        orig_probe = await loop.run_in_executor(None, probe_media, src_local)
        if media_type == "photo":
            await loop.run_in_executor(None, convert_photo, src_local, dst_local, prof.photo)
        else:
            await loop.run_in_executor(None, convert_video, src_local, dst_local, prof.video, orig_probe)

        result = await loop.run_in_executor(
            None, generate_visual_comparison, src_local, dst_local, media_type, work_dir, orig_probe
        )
        return {
            **result,
            "original_filename": req.filename,
            "converted_filename": out_name,
            "profile_name": prof.name,
            "hdr_format": orig_probe.hdr_format,
        }


class BenchmarkRequest(BaseModel):
    mode: str
    item_id: str
    filename: str
    user_id: str = ""
    source_id: str = ""
    profile_ids: list[str] = Field(default_factory=lambda: ["immichslim_default", "4k_archival"])


@app.post("/api/inspector/benchmark")
async def inspector_benchmark(req: BenchmarkRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    profiles = [cfg.get_profile(pid) for pid in req.profile_ids[:2]] or [cfg.get_profile("immichslim_default")]
    loop = asyncio.get_running_loop()
    with rt.temp_mgr.asset_scope(f"bench_{req.item_id[:20]}") as work_dir:
        src_local = work_dir / req.filename
        if req.mode == "internal":
            found = cfg.find_user(req.user_id)
            if not found:
                raise HTTPException(status_code=404, detail="User not found")
            _inst, user = found
            await ImmichClient(user.server_url, user.api_key).download_original(req.item_id, src_local)
        else:
            src_cfg = next((s for s in cfg.external_sources if s.id == req.source_id), None)
            if not src_cfg:
                raise HTTPException(status_code=404, detail="External source not found")
            await loop.run_in_executor(None, get_storage_backend(src_cfg).copy_to_temp, req.item_id, src_local)
        orig_probe = await loop.run_in_executor(None, probe_media, src_local)
        result = await loop.run_in_executor(None, benchmark_video_sample, src_local, profiles, work_dir, orig_probe)
        return {**result, "filename": req.filename}


@app.post("/api/system/backup")
def system_backup() -> Response:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    with rt.temp_mgr.asset_scope("backup_export") as work_dir:
        db_snap = rt.db.create_vacuum_backup(work_dir / "immichslim.db")
        zip_path = work_dir / "immichslim_backup.zip"
        sanitized_cfg = json.dumps(mask_config(cfg), indent=2)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_snap, arcname="immichslim.db")
            zf.writestr("config_sanitized.json", sanitized_cfg)
        data = zip_path.read_bytes()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="immichslim_backup.zip"'},
    )


@app.get("/api/jobs/interrupted")
def list_interrupted_jobs() -> list[dict[str, Any]]:
    return get_runtime().db.get_interrupted_jobs()


@app.post("/api/jobs/{job_id}/resume")
async def resume_interrupted_job_endpoint(job_id: str) -> dict[str, Any]:
    rt = get_runtime()
    try:
        new_job_id = await rt.pipeline.resume_interrupted_job(rt.cfg_mgr.get(), job_id)
        return {"ok": True, "job_id": new_job_id, "resumed_from": job_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/jobs/logs")
def job_logs() -> list[dict[str, Any]]:
    return list(get_runtime().pipeline.logs)


@app.get("/api/history")
def get_history(
    mode: str | None = None,
    action_type: str | None = None,
    profile_id: str | None = None,
    status: str | None = None,
    search: str | None = None,
    limit: int = Query(default=200, le=2000),
    offset: int = 0,
) -> list[dict[str, Any]]:
    return get_runtime().db.query_history(
        mode=mode,
        action_type=action_type,
        profile_id=profile_id,
        status=status,
        search=search,
        limit=limit,
        offset=offset,
    )


@app.get("/api/history/export/csv")
def export_history_csv() -> Response:
    csv_text = get_runtime().db.export_history_csv()
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=immichslim_history.csv"},
    )


@app.get("/api/history/export/json")
def export_history_json() -> Response:
    rows = get_runtime().db.query_history(limit=10000)
    return Response(
        content=json.dumps(rows, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=immichslim_history.json"},
    )


@app.get("/api/schedule/generate")
def schedule_generate(
    mode: str = "internal",
    profile_id: str = "immichslim_default",
    hour: int = 2,
    minute: int = 30,
    dry_run: bool = False,
) -> dict[str, str]:
    return generate_schedule_snippets(
        mode=mode,
        profile_id=profile_id,
        hour=hour,
        minute=minute,
        dry_run=dry_run,
    )


@app.websocket("/ws/events")
async def websocket_events(ws: WebSocket) -> None:
    if not _is_request_authenticated(ws.headers, ws.cookies):
        await ws.close(code=4401)
        return
    await ws.accept()
    rt = get_runtime()
    q = rt.pipeline.subscribe()
    try:
        # Send initial state snapshot immediately
        init_state = rt.pipeline.state.to_dict()
        init_state["temp"] = rt.temp_mgr.get_stats()
        init_state["load"] = rt.load_guard.latest.to_dict()
        init_state["mac_load"] = get_local_host_load()
        init_state["instance_loads"] = list(rt.load_guard.instance_readings.values())
        await ws.send_text(json.dumps({"type": "state", "data": init_state}))
        await ws.send_text(json.dumps({"type": "scan_state", "data": rt.scan_mgr.get_all_states()}))
        for entry in list(rt.pipeline.logs)[-50:]:
            await ws.send_text(json.dumps({"type": "log", "data": entry}))

        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=15.0)
                await ws.send_text(msg)
            except asyncio.TimeoutError:
                await ws.send_text(json.dumps({"type": "ping"}))
    except WebSocketDisconnect:
        pass
    finally:
        rt.pipeline.unsubscribe(q)


# Serve built frontend SPA when available
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/") or full_path.startswith("ws/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.exists() and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(
            str(FRONTEND_DIST / "index.html"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )
