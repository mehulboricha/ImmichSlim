"""FastAPI server for ImmichSlim Web GUI, REST API, and real-time WebSocket streaming."""

from __future__ import annotations

import asyncio
import copy
import hmac
import json
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.auth import (
    SESSION_COOKIE_NAME,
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
    ImmichUserConfig,
    LoadGuardConfig,
    RootConfig,
    build_output_filename,
    mask_config,
    resolve_admin_immich_credentials,
)
from backend.database import Database
from backend.external_source import get_storage_backend, scan_external_candidates
from backend.immich_client import ImmichClient, classify_internal_candidates
from backend.load_guard import LoadGuard
from backend.media_engine import (
    convert_photo,
    convert_video,
    generate_visual_comparison,
    get_exiftool,
    probe_media,
)
from backend.pipeline import PipelineManager
from backend.power_guard import get_battery_status
from backend.preflight import check_preflight
from backend.scheduler import generate_schedule_snippets
from backend.temp_manager import TempManager


class AppRuntime:
    def __init__(self) -> None:
        self.cfg_mgr = ConfigManager()
        cfg = self.cfg_mgr.load()
        self.db = Database(cfg.app.db_path)
        self.temp_mgr = TempManager(cfg.app.temp_dir)
        self.load_guard = LoadGuard(db=self.db)
        self.pipeline = PipelineManager(self.db, self.temp_mgr, self.load_guard)
        self._load_task: asyncio.Task[None] | None = None


runtime: AppRuntime | None = None


def get_runtime() -> AppRuntime:
    global runtime
    if runtime is None:
        runtime = AppRuntime()
    return runtime


async def _background_load_poller(rt: AppRuntime) -> None:
    while True:
        try:
            cfg = rt.cfg_mgr.get()
            if cfg.load_guard.enabled:
                await rt.load_guard.probe(cfg.load_guard)
                await rt.pipeline.emit_state()
            await asyncio.sleep(max(3, cfg.load_guard.poll_interval_sec))
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    rt = get_runtime()
    # Automatic lifecycle cleanup on server startup
    rt.temp_mgr.startup_sweep()
    rt._load_task = asyncio.create_task(_background_load_poller(rt))
    try:
        yield
    finally:
        if rt._load_task:
            rt._load_task.cancel()
        # Automatic lifecycle cleanup on server shutdown
        rt.temp_mgr.shutdown_wipe()
        get_exiftool().shutdown()
        rt.db.close()


app = FastAPI(
    title="ImmichSlim",
    version="1.0.0",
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


@app.middleware("http")
async def auth_middleware(request: Request, call_next: Any) -> Response:
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/"):
        return await call_next(request)
    if path in ("/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"):
        return await call_next(request)
    if not _is_request_authenticated(request.headers, request.cookies):
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})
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


class RetryFailedRequest(BaseModel):
    history_ids: list[int] | None = None
    dry_run: bool = False


class ExternalTrashRestoreRequest(BaseModel):
    source_id: str
    rel_paths: list[str]


class ExternalTrashPurgeRequest(BaseModel):
    source_id: str
    older_than_days: int | None = None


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
def auth_login(req: LoginRequest, response: Response) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    user_ok = hmac.compare_digest(req.username.strip(), cfg.auth.username)
    pass_ok = verify_password(req.password, cfg.auth.password_hash)
    if not (user_ok and pass_ok):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = create_session_token(
        cfg.auth.username, cfg.auth.session_secret, ttl_hours=cfg.auth.session_ttl_hours
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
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
def auth_change_credentials(req: ChangeCredentialsRequest, response: Response) -> dict[str, Any]:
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
    reading = await rt.load_guard.probe(cfg.load_guard)
    return {
        "reading": reading.to_dict(),
        "threshold": cfg.load_guard.max_load_threshold,
        "samples": rt.db.get_recent_load_samples(120),
    }


@app.post("/api/load/test")
async def test_load_guard(cfg: LoadGuardConfig) -> dict[str, Any]:
    rt = get_runtime()
    root_cfg = rt.cfg_mgr.get()
    existing = root_cfg.load_guard
    if cfg.ssh_password.startswith("••••"):
        cfg.ssh_password = existing.ssh_password
    if cfg.immich_admin_api_key.startswith("••••"):
        cfg.immich_admin_api_key = existing.immich_admin_api_key
    reading = await rt.load_guard.probe(cfg)
    out = reading.to_dict()

    if cfg.check_immich_jobs:
        creds = resolve_admin_immich_credentials(root_cfg, override_lg=cfg)
        if not creds:
            out["immich_queue_status"] = "No Admin API key found (configure one below or test an Admin user)"
        else:
            url, key, label = creds
            try:
                client = ImmichClient(url, key)
                me = await client.test_connection()
                if not me.get("is_admin"):
                    out["immich_queue_status"] = f"{label} is a Standard User (isAdmin=false) — /api/jobs requires an Admin API key"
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
    if user.api_key.startswith("••••"):
        for existing in rt.cfg_mgr.get().immich_users:
            if existing.id == user.id:
                user.api_key = existing.api_key
                break
    client = ImmichClient(user.server_url, user.api_key)
    try:
        res = await client.test_connection()
        # Persist detected is_admin status if this user is already saved in config
        cfg = copy.deepcopy(rt.cfg_mgr.get())
        for saved_u in cfg.immich_users:
            if saved_u.id == user.id:
                saved_u.is_admin = bool(res.get("is_admin", False))
                rt.cfg_mgr.save(cfg)
                break
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/internal/scan")
async def scan_internal(
    user_id: str = "all",
    media_filter: str = "all",
    global_age_days: int | None = None,
    live_age_mode: str | None = None,
    live_custom_days: int | None = None,
    profile_id: str | None = None,
) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    prof = copy.deepcopy(cfg.get_profile(profile_id))
    if live_age_mode in ("same_as_global", "immediate", "custom_days"):
        prof.live_photo.age_mode = live_age_mode  # type: ignore[assignment]
    if live_custom_days is not None:
        prof.live_photo.custom_age_days = live_custom_days
    age_days = cfg.performance.global_age_days if global_age_days is None else global_age_days

    all_candidates: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for u in cfg.immich_users:
        if not u.enabled:
            continue
        if user_id != "all" and u.id != user_id:
            continue
        try:
            client = ImmichClient(u.server_url, u.api_key)
            raw_assets = await client.search_internal_assets()
            cands = classify_internal_candidates(
                raw_assets, u, age_days, prof, media_filter=media_filter
            )
            all_candidates.extend(cands)
        except Exception as exc:
            errors.append({"user": u.name, "error": str(exc)})

    total_bytes = sum(c.get("size_bytes", 0) for c in all_candidates)
    live_mov_bytes = sum(c.get("live_photo_video_size", 0) for c in all_candidates if c.get("eligible_live_strip"))
    return {
        "candidates": all_candidates,
        "count": len(all_candidates),
        "total_bytes": total_bytes,
        "live_mov_reclaimable_bytes": live_mov_bytes,
        "errors": errors,
    }


@app.get("/api/internal/thumbnail/{user_id}/{asset_id}")
async def proxy_thumbnail(user_id: str, asset_id: str) -> Response:
    rt = get_runtime()
    user = next((u for u in rt.cfg_mgr.get().immich_users if u.id == user_id), None)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        client = ImmichClient(user.server_url, user.api_key)
        content, ctype = await client.fetch_thumbnail(asset_id)
        return Response(content=content, media_type=ctype)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/internal/restore-trash")
async def restore_from_trash(req: RestoreTrashRequest) -> dict[str, Any]:
    rt = get_runtime()
    user = next((u for u in rt.cfg_mgr.get().immich_users if u.id == req.user_id), None)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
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


@app.get("/api/external/scan")
def scan_external(
    source_id: str = "all",
    media_filter: str = "all",
    global_age_days: int | None = None,
    live_age_mode: str | None = None,
    live_custom_days: int | None = None,
    profile_id: str | None = None,
) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    prof = copy.deepcopy(cfg.get_profile(profile_id))
    if live_age_mode in ("same_as_global", "immediate", "custom_days"):
        prof.live_photo.age_mode = live_age_mode  # type: ignore[assignment]
    if live_custom_days is not None:
        prof.live_photo.custom_age_days = live_custom_days
    age_days = cfg.performance.global_age_days if global_age_days is None else global_age_days

    candidates: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for src in cfg.external_sources:
        if not src.enabled:
            continue
        if source_id != "all" and src.id != source_id:
            continue
        try:
            cands = scan_external_candidates(
                src,
                global_age_days=age_days,
                profile=prof,
                temp_dir=rt.temp_mgr.temp_dir,
                media_filter=media_filter,
            )
            candidates.extend(cands)
        except Exception as exc:
            errors.append({"source": src.name, "error": str(exc)})

    return {
        "candidates": candidates,
        "count": len(candidates),
        "total_bytes": sum(c.get("size_bytes", 0) for c in candidates),
        "live_verified_count": sum(1 for c in candidates if c.get("live_verified")),
        "live_warning_count": sum(1 for c in candidates if c.get("safety_warning")),
        "errors": errors,
    }


@app.post("/api/jobs/start")
async def start_job(req: StartJobRequest) -> dict[str, Any]:
    rt = get_runtime()
    cfg = rt.cfg_mgr.get()
    prof = cfg.get_profile(req.profile_id)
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


@app.get("/api/external/trash")
def list_external_trash(source_id: str) -> dict[str, Any]:
    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")
    try:
        items = get_storage_backend(src).list_mirror_trash()
        total_bytes = sum(int(i.get("size_bytes", 0)) for i in items)
        return {"source_id": source_id, "items": items, "count": len(items), "total_bytes": total_bytes}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/external/trash/restore")
def restore_external_trash(req: ExternalTrashRestoreRequest) -> dict[str, Any]:
    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == req.source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")
    backend = get_storage_backend(src)
    restored = [backend.restore_from_mirror_trash(p) for p in req.rel_paths]
    return {"ok": True, "restored": restored}


@app.post("/api/external/trash/purge")
def purge_external_trash(req: ExternalTrashPurgeRequest) -> dict[str, Any]:
    rt = get_runtime()
    src = next((s for s in rt.cfg_mgr.get().external_sources if s.id == req.source_id), None)
    if not src:
        raise HTTPException(status_code=404, detail="External source not found")
    res = get_storage_backend(src).purge_mirror_trash(older_than_days=req.older_than_days)
    return {"ok": True, **res}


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
    prof = cfg.get_profile(req.profile_id)
    media_type = "video" if req.media_type == "video" else "photo"
    out_name = build_output_filename(req.filename, media_type, prof)

    loop = asyncio.get_running_loop()
    with rt.temp_mgr.asset_scope(f"vis_{req.item_id[:24]}") as work_dir:
        src_local = work_dir / req.filename
        dst_local = work_dir / out_name

        if req.mode == "internal":
            user = next((u for u in cfg.immich_users if u.id == req.user_id), None)
            if not user:
                raise HTTPException(status_code=404, detail="User not found")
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
        await ws.send_text(json.dumps({"type": "state", "data": init_state}))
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
        return FileResponse(str(FRONTEND_DIST / "index.html"))
