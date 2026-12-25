"""Immich REST API client for Mode 1 (Multi-User Internal Library) & External Scan triggers."""

from __future__ import annotations

import json
import mimetypes
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import (
    ConversionProfile,
    ImmichUserConfig,
    resolve_live_photo_age_days,
)
from backend.media_engine import evaluate_profile_skip_reason

# Per-server-URL cached (major, minor, patch, raw_version)
_SERVER_VERSION_CACHE: dict[str, tuple[int, int, int, str]] = {}


def parse_immich_version(raw: str | None) -> tuple[int, int, int]:
    """Parse Immich version string like 'v4.0.1' or '1.132.0' into (major, minor, patch)."""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(raw or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def format_immich_error(resp: httpx.Response) -> str:
    """Format Immich v4 ValidationIssueDto and legacy error bodies into readable text."""
    try:
        body = resp.json()
    except Exception:
        return (resp.text or f"HTTP {resp.status_code}")[:400]
    if isinstance(body, dict):
        msg = str(body.get("message") or body.get("error") or f"HTTP {resp.status_code}")
        issues = body.get("errors")
        if isinstance(issues, list) and issues:
            parts: list[str] = []
            for iss in issues[:5]:
                if isinstance(iss, dict):
                    path = ".".join(str(p) for p in (iss.get("path") or []))
                    imsg = str(iss.get("message") or iss)
                    parts.append(f"{path}: {imsg}" if path else imsg)
                else:
                    parts.append(str(iss))
            return f"{msg} ({'; '.join(parts)})"
        return msg
    return str(body)[:400]


def is_immichslim_optimized_asset(asset: dict[str, Any]) -> bool:
    """Check whether an Immich asset was already uploaded/tagged by ImmichSlim (v4 metadata or legacy deviceId)."""
    if asset.get("deviceId") == "ImmichSlim":
        return True
    meta = asset.get("metadata")
    if isinstance(meta, dict):
        val = meta.get("immichslim")
        if isinstance(val, dict) and val.get("optimized") is True:
            return True
    elif isinstance(meta, list):
        for entry in meta:
            if isinstance(entry, dict) and entry.get("key") == "immichslim":
                val = entry.get("value")
                if isinstance(val, dict) and val.get("optimized") is True:
                    return True
    return False


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _asset_age_days(asset: dict[str, Any], now: datetime | None = None) -> float:
    ref = now or datetime.now(timezone.utc)
    dt = (
        _parse_iso_datetime(asset.get("localDateTime"))
        or _parse_iso_datetime(asset.get("fileCreatedAt"))
        or _parse_iso_datetime(asset.get("createdAt"))
    )
    if not dt:
        return 0.0
    return max(0.0, (ref - dt).total_seconds() / 86400.0)


def is_internal_asset(asset: dict[str, Any]) -> bool:
    """Strict internal-only filter: exclude external, locked-folder, trashed, or offline assets."""
    if asset.get("isExternal") is True:
        return False
    if asset.get("libraryId"):
        return False
    if str(asset.get("visibility") or "").lower() == "locked":
        return False
    if asset.get("isTrashed") is True:
        return False
    if asset.get("isOffline") is True:
        return False
    return True


class ImmichClient:
    """Async REST client for an Immich user or admin connection."""

    def __init__(self, server_url: str, api_key: str, timeout: float = 60.0) -> None:
        self.base_url = server_url.rstrip("/")
        if not self.base_url.endswith("/api"):
            self.api_url = f"{self.base_url}/api"
        else:
            self.api_url = self.base_url
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "Accept": "application/json",
        }

    def _json_headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def get_server_version(
        self,
        *,
        force_refresh: bool = False,
        client: httpx.AsyncClient | None = None,
    ) -> tuple[int, int, int, str]:
        """Detect & cache Immich server version via GET /api/server/about."""
        if not force_refresh and self.api_url in _SERVER_VERSION_CACHE:
            return _SERVER_VERSION_CACHE[self.api_url]
        raw_ver = "unknown"
        try:
            if client is not None:
                ver_resp = await client.get(f"{self.api_url}/server/about", headers=self._headers())
            else:
                async with httpx.AsyncClient(timeout=10.0) as hc:
                    ver_resp = await hc.get(f"{self.api_url}/server/about", headers=self._headers())
            if ver_resp.status_code == 200:
                raw_ver = str(ver_resp.json().get("version") or "unknown")
        except Exception:
            pass
        maj, mino, pat = parse_immich_version(raw_ver)
        info = (maj, mino, pat, raw_ver)
        if maj > 0:
            _SERVER_VERSION_CACHE[self.api_url] = info
        return info

    async def is_v4(self) -> bool:
        maj, _m, _p, _raw = await self.get_server_version()
        return maj >= 4

    async def test_connection(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            me_resp = await client.get(f"{self.api_url}/users/me", headers=self._headers())
            me_resp.raise_for_status()
            me = me_resp.json()

            maj, _m, _p, version = await self.get_server_version(force_refresh=True, client=client)

            return {
                "ok": True,
                "user_id": me.get("id", ""),
                "email": me.get("email", ""),
                "name": me.get("name", ""),
                "is_admin": bool(me.get("isAdmin", False)),
                "server_version": version,
                "major_version": maj,
                "is_v4": maj >= 4,
            }

    async def search_internal_assets(
        self,
        page_size: int = 250,
        max_pages: int = 40,
    ) -> list[dict[str, Any]]:
        """Paginate POST /api/search/metadata using cursor (v4) or page fallback, enforcing strict internal-only filter."""
        assets: list[dict[str, Any]] = []
        self.last_locked_skipped_count = 0
        cursor: str | None = None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(1, max_pages + 1):
                payload: dict[str, Any] = {
                    "isExternal": False,
                    "isTrashed": False,
                    "withExif": True,
                    "size": page_size,
                }
                if cursor is not None:
                    payload["cursor"] = cursor
                else:
                    payload["page"] = page
                resp = await client.post(
                    f"{self.api_url}/search/metadata",
                    headers=self._json_headers(),
                    json=payload,
                )
                if resp.status_code == 400 and "cursor" in payload:
                    # Legacy server rejected cursor field -> retry with page
                    payload.pop("cursor", None)
                    payload["page"] = page
                    resp = await client.post(
                        f"{self.api_url}/search/metadata",
                        headers=self._json_headers(),
                        json=payload,
                    )
                resp.raise_for_status()
                body = resp.json()
                assets_obj = body.get("assets") or {}
                items = assets_obj.get("items") or []
                if not items:
                    break
                for a in items:
                    if str(a.get("visibility") or "").lower() == "locked":
                        self.last_locked_skipped_count += 1
                        continue
                    if is_internal_asset(a):
                        assets.append(a)
                next_cursor = assets_obj.get("cursor")
                next_page = assets_obj.get("nextPage")
                if next_cursor:
                    cursor = str(next_cursor)
                elif next_page and not str(next_page).isdigit():
                    cursor = str(next_page)
                elif not next_page:
                    break
                else:
                    cursor = None
        return assets

    async def search_all_assets_for_dedup(
        self,
        include_external: bool = False,
        page_size: int = 250,
        max_pages: int = 400,
    ) -> list[dict[str, Any]]:
        """Paginate POST /api/search/metadata across large libraries for duplicate detection."""
        assets: list[dict[str, Any]] = []
        cursor: str | None = None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(1, max_pages + 1):
                payload: dict[str, Any] = {
                    "isTrashed": False,
                    "withExif": True,
                    "size": page_size,
                }
                if cursor is not None:
                    payload["cursor"] = cursor
                else:
                    payload["page"] = page
                if not include_external:
                    payload["isExternal"] = False
                resp = await client.post(
                    f"{self.api_url}/search/metadata",
                    headers=self._json_headers(),
                    json=payload,
                )
                if resp.status_code == 400 and "cursor" in payload:
                    payload.pop("cursor", None)
                    payload["page"] = page
                    resp = await client.post(
                        f"{self.api_url}/search/metadata",
                        headers=self._json_headers(),
                        json=payload,
                    )
                resp.raise_for_status()
                body = resp.json()
                assets_obj = body.get("assets") or {}
                items = assets_obj.get("items") or []
                if not items:
                    break
                for a in items:
                    if a.get("isTrashed") or a.get("isOffline"):
                        continue
                    if str(a.get("visibility") or "").lower() == "locked":
                        continue
                    if not include_external and not is_internal_asset(a):
                        continue
                    assets.append(a)
                next_cursor = assets_obj.get("cursor")
                next_page = assets_obj.get("nextPage")
                if next_cursor:
                    cursor = str(next_cursor)
                elif next_page and not str(next_page).isdigit():
                    cursor = str(next_page)
                elif not next_page:
                    break
                else:
                    cursor = None
        return assets

    async def get_asset(self, asset_id: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{self.api_url}/assets/{asset_id}", headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    async def download_original(self, asset_id: str, dst_path: Path) -> int:
        part_path = dst_path.with_name(f".{dst_path.name}.part")
        async with httpx.AsyncClient(timeout=300.0) as client:
            async with client.stream(
                "GET",
                f"{self.api_url}/assets/{asset_id}/original",
                headers=self._headers(),
            ) as resp:
                resp.raise_for_status()
                total = 0
                with part_path.open("wb") as fh:
                    async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                        fh.write(chunk)
                        total += len(chunk)
                if total == 0:
                    part_path.unlink(missing_ok=True)
                    raise OSError(f"Downloaded 0 bytes for Immich asset {asset_id}")
                part_path.replace(dst_path)
                return total

    async def fetch_thumbnail(self, asset_id: str) -> tuple[bytes, str]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{self.api_url}/assets/{asset_id}/thumbnail",
                params={"size": "thumbnail"},
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.content, resp.headers.get("content-type", "image/jpeg")

    async def get_asset_albums(self, asset_id: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{self.api_url}/albums",
                params={"assetId": asset_id},
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.json()

    async def add_asset_to_album(self, album_id: str, asset_id: str) -> None:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.put(
                f"{self.api_url}/albums/{album_id}/assets",
                headers=self._json_headers(),
                json={"ids": [asset_id]},
            )
            resp.raise_for_status()

    async def upload_asset(
        self,
        file_path: Path,
        file_created_at: str,
        file_modified_at: str,
        is_favorite: bool = False,
        live_photo_video_id: str | None = None,
        sidecar_bytes: bytes | None = None,
        sidecar_filename: str = "sidecar.xmp",
        duration_ms: int | float | None = None,
        profile_id: str = "",
    ) -> dict[str, Any]:
        mime_type, _ = mimetypes.guess_type(str(file_path))
        if not mime_type:
            mime_type = "application/octet-stream"
        stat = file_path.stat()
        v4 = await self.is_v4()

        data: dict[str, Any] = {
            "fileCreatedAt": file_created_at,
            "fileModifiedAt": file_modified_at,
            "isFavorite": str(is_favorite).lower(),
        }
        if v4:
            # Immich v4 removed deviceId & deviceAssetId (#33871) and accepts numeric ms duration (#33705)
            data["metadata"] = json.dumps(
                {
                    "immichslim": {
                        "optimized": True,
                        "version": "1.2.0",
                        "profile": profile_id or "default",
                    }
                }
            )
            if duration_ms is not None and float(duration_ms) >= 0:
                data["duration"] = str(int(round(float(duration_ms))))
        else:
            data["deviceAssetId"] = f"immichslim-{file_path.stem}-{stat.st_size}"
            data["deviceId"] = "ImmichSlim"

        if live_photo_video_id:
            data["livePhotoVideoId"] = live_photo_video_id

        async with httpx.AsyncClient(timeout=600.0) as client:
            with file_path.open("rb") as fh:
                files: dict[str, Any] = {"assetData": (file_path.name, fh, mime_type)}
                if sidecar_bytes:
                    files["sidecarData"] = (sidecar_filename, sidecar_bytes, "application/xml")
                resp = await client.post(
                    f"{self.api_url}/assets",
                    headers={"x-api-key": self.api_key, "Accept": "application/json"},
                    data=data,
                    files=files,
                )
            if resp.is_error:
                raise RuntimeError(f"Upload failed ({resp.status_code}): {format_immich_error(resp)}")
            return resp.json()

    async def set_asset_metadata(self, asset_id: str, key: str, value: dict[str, Any]) -> bool:
        """Set Immich v4 key-value asset metadata via PUT /api/assets/{id}/metadata."""
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.put(
                    f"{self.api_url}/assets/{asset_id}/metadata",
                    headers=self._json_headers(),
                    json={"items": [{"key": key, "value": value}]},
                )
                if resp.status_code in (404, 405):
                    return False
                resp.raise_for_status()
                return True
        except Exception:
            return False

    async def copy_asset_metadata(
        self,
        source_id: str,
        target_id: str,
        *,
        albums: bool = True,
        favorite: bool = True,
        shared_links: bool = True,
        sidecar: bool = True,
        stack: bool = True,
    ) -> bool:
        """Atomic Immich v4 metadata copy via PUT /api/assets/copy. Returns False if endpoint unavailable."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.put(
                f"{self.api_url}/assets/copy",
                headers=self._json_headers(),
                json={
                    "sourceId": source_id,
                    "targetId": target_id,
                    "albums": albums,
                    "favorite": favorite,
                    "sharedLinks": shared_links,
                    "sidecar": sidecar,
                    "stack": stack,
                },
            )
            if resp.status_code in (404, 405):
                return False
            resp.raise_for_status()
            return True

    async def get_asset_edits(self, asset_id: str) -> list[dict[str, Any]]:
        """Check Immich v4 non-destructive edits via GET /api/assets/{id}/edits."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{self.api_url}/assets/{asset_id}/edits", headers=self._headers())
            if resp.status_code in (404, 405):
                return []
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else (data.get("edits") or [])

    async def get_asset_faces(self, asset_id: str) -> list[dict[str, Any]]:
        """Fetch detected/manual faces for an asset via GET /api/faces?id={assetId}."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{self.api_url}/faces",
                params={"id": asset_id},
                headers=self._headers(),
            )
            if resp.status_code in (404, 405):
                return []
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []

    async def list_ml_duplicates(self) -> list[dict[str, Any]]:
        """Fetch Immich's native server-side ML duplicate clusters via GET /api/duplicates."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{self.api_url}/duplicates", headers=self._headers())
            if resp.status_code in (404, 405):
                return []
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []

    async def update_asset(self, asset_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update asset via PATCH /api/assets/{id} (v4) with automatic PUT fallback for older servers."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.patch(
                f"{self.api_url}/assets/{asset_id}",
                headers=self._json_headers(),
                json=payload,
            )
            if resp.status_code in (404, 405):
                resp = await client.put(
                    f"{self.api_url}/assets/{asset_id}",
                    headers=self._json_headers(),
                    json=payload,
                )
            resp.raise_for_status()
            return resp.json()

    async def trash_assets(self, asset_ids: list[str]) -> None:
        """Move assets to Immich Trash (force=False — never permanently delete)."""
        if not asset_ids:
            return
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                "DELETE",
                f"{self.api_url}/assets",
                headers=self._json_headers(),
                json={"ids": asset_ids, "force": False},
            )
            resp.raise_for_status()

    async def list_trashed_assets(
        self,
        page_size: int = 250,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        """Paginate POST /api/search/metadata for trashed internal assets only."""
        assets: list[dict[str, Any]] = []
        cursor: str | None = None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(1, max_pages + 1):
                payload: dict[str, Any] = {
                    "isExternal": False,
                    "isTrashed": True,
                    "withDeleted": True,
                    "withExif": True,
                    "size": page_size,
                }
                if cursor is not None:
                    payload["cursor"] = cursor
                else:
                    payload["page"] = page
                resp = await client.post(
                    f"{self.api_url}/search/metadata",
                    headers=self._json_headers(),
                    json=payload,
                )
                if resp.status_code == 400 and "cursor" in payload:
                    payload.pop("cursor", None)
                    payload["page"] = page
                    resp = await client.post(
                        f"{self.api_url}/search/metadata",
                        headers=self._json_headers(),
                        json=payload,
                    )
                resp.raise_for_status()
                body = resp.json()
                assets_obj = body.get("assets") or {}
                items = assets_obj.get("items") or []
                if not items:
                    break
                for a in items:
                    if a.get("isTrashed") is True and a.get("isExternal") is not True and not a.get("libraryId"):
                        assets.append(a)
                next_cursor = assets_obj.get("cursor")
                next_page = assets_obj.get("nextPage")
                if next_cursor:
                    cursor = str(next_cursor)
                elif next_page and not str(next_page).isdigit():
                    cursor = str(next_page)
                elif not next_page:
                    break
                else:
                    cursor = None
        return assets

    async def permanently_delete_assets(self, asset_ids: list[str]) -> None:
        """Permanently delete trashed assets via DELETE /api/assets (force=True)."""
        if not asset_ids:
            return
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                "DELETE",
                f"{self.api_url}/assets",
                headers=self._json_headers(),
                json={"ids": asset_ids, "force": True},
            )
            resp.raise_for_status()

    async def empty_trash(self) -> None:
        """Empty the user's Immich Trash via POST /api/trash/empty."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{self.api_url}/trash/empty", headers=self._json_headers())
            resp.raise_for_status()

    async def restore_from_trash(self, asset_ids: list[str]) -> None:
        """Restore previously trashed assets via Immich Trash restore endpoint."""
        if not asset_ids:
            return
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.api_url}/trash/restore/assets",
                headers=self._json_headers(),
                json={"ids": asset_ids},
            )
            resp.raise_for_status()

    async def strip_live_photo_companion(self, still_asset_id: str, live_video_id: str) -> None:
        """API-safe Live Photo strip: unlink livePhotoVideoId, then trash companion .mov."""
        await self.update_asset(still_asset_id, {"livePhotoVideoId": None})
        await self.trash_assets([live_video_id])

    async def list_libraries(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(f"{self.api_url}/libraries", headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    async def trigger_library_scan(self, library_id: str) -> None:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(f"{self.api_url}/libraries/{library_id}/scan", headers=self._headers())
            resp.raise_for_status()

    async def get_queued_job_count(self) -> int:
        """Query GET /api/queues (Immich v4) with automatic fallback to GET /api/jobs (v2/v3)."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{self.api_url}/queues", headers=self._headers())
            if resp.status_code not in (404, 405):
                resp.raise_for_status()
                data = resp.json()
                total = 0
                if isinstance(data, list):
                    for q in data:
                        if isinstance(q, dict):
                            stats = q.get("statistics") or {}
                            total += int(stats.get("active", 0)) + int(stats.get("waiting", 0))
                    return total
            resp = await client.get(f"{self.api_url}/jobs", headers=self._headers())
            resp.raise_for_status()
            data = resp.json()
            total = 0
            for q in data.values() if isinstance(data, dict) else []:
                if isinstance(q, dict):
                    counts = q.get("jobCounts") or {}
                    total += int(counts.get("active", 0)) + int(counts.get("waiting", 0))
            return total

    async def get_stack(self, stack_id: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(f"{self.api_url}/stacks/{stack_id}", headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    async def create_stack(self, asset_ids: list[str]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{self.api_url}/stacks",
                headers=self._json_headers(),
                json={"assetIds": asset_ids},
            )
            resp.raise_for_status()
            return resp.json()

    async def assign_tags(self, asset_ids: list[str], tag_ids: list[str]) -> None:
        """Bulk assign Immich tags to assets via PUT /api/tags/assets."""
        if not asset_ids or not tag_ids:
            return
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.put(
                f"{self.api_url}/tags/assets",
                headers=self._json_headers(),
                json={"assetIds": asset_ids, "tagIds": tag_ids},
            )
            resp.raise_for_status()


def classify_internal_candidates(
    assets: list[dict[str, Any]],
    user: ImmichUserConfig,
    global_age_days: int,
    profile: ConversionProfile,
    media_filter: str = "all",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Evaluate internal assets against independent Global Age & Live Photo Age rules."""
    live_age_threshold = resolve_live_photo_age_days(global_age_days, profile.live_photo)
    asset_by_id = {a["id"]: a for a in assets if "id" in a}

    # Track companion video IDs so we don't double-process a Live Photo's .mov as a standalone video
    linked_live_video_ids = {
        a.get("livePhotoVideoId") for a in assets if a.get("livePhotoVideoId")
    }

    candidates: list[dict[str, Any]] = []
    for asset in assets:
        if not is_internal_asset(asset):
            continue

        aid = asset.get("id", "")
        if aid in linked_live_video_ids:
            continue  # Handled via parent still asset's Live Photo rule
        if is_immichslim_optimized_asset(asset):
            continue  # Already optimized & uploaded by ImmichSlim

        atype = str(asset.get("type", "")).upper()  # IMAGE | VIDEO
        filename = asset.get("originalFileName") or Path(asset.get("originalPath", "")).name
        age_days = _asset_age_days(asset, now=now)
        exif = asset.get("exifInfo") or {}
        file_size = int(exif.get("fileSizeInByte") or 0)
        make_str = str(exif.get("make") or "").strip()
        model_str = str(exif.get("model") or "").strip()
        fps_val = float(exif.get("fps") or 0.0)
        is_slowmo = atype == "VIDEO" and fps_val >= 65.0

        live_vid_id = asset.get("livePhotoVideoId")
        is_live = bool(live_vid_id)
        fn_lower = filename.lower()
        is_android_motion = (
            atype == "IMAGE"
            and not is_live
            and (fn_lower.endswith(".mp.jpg") or fn_lower.startswith("mvimg"))
        )
        live_vid_asset = asset_by_id.get(live_vid_id) if live_vid_id else None
        live_vid_size = int(((live_vid_asset or {}).get("exifInfo") or {}).get("fileSizeInByte") or 0)

        is_hdr_video = False
        if atype == "VIDEO":
            colorspace = str(exif.get("colorSpace") or "").lower()
            is_hdr_video = "bt2020" in colorspace or "hlg" in colorspace or "pq" in colorspace

        # Apply UI media_filter
        if media_filter == "photos" and atype != "IMAGE":
            continue
        if media_filter == "videos" and atype != "VIDEO":
            continue
        if media_filter == "hdr" and not (atype == "VIDEO" and is_hdr_video):
            continue
        if media_filter == "live" and not (is_live or is_android_motion):
            continue

        eligible_live_strip = (
            (profile.live_photo.policy == "strip")
            and (is_live or (is_android_motion and profile.live_photo.include_android_motion_photos))
            and (age_days >= live_age_threshold)
        )
        media_kind = "photo" if atype == "IMAGE" else "video"
        skip_reason = evaluate_profile_skip_reason(filename, media_kind, profile)
        # When Live Photo policy is 'keep', protect Live Photos so converting/trashing the still doesn't orphan the .MOV pair
        protect_live_still = is_live and profile.live_photo.policy == "keep"
        eligible_convert = (not protect_live_still) and (age_days >= global_age_days) and (skip_reason is None)

        if not eligible_live_strip and not eligible_convert:
            continue

        stack_info = asset.get("stack") or {}
        stack_id = stack_info.get("id") or asset.get("stackId") or ""

        candidates.append(
            {
                "id": aid,
                "mode": "internal",
                "user_id": user.id,
                "user_name": user.name,
                "instance_id": user.instance_id,
                "instance_name": user.instance_name,
                "filename": filename,
                "original_path": asset.get("originalPath", filename),
                "media_type": media_kind,
                "age_days": round(age_days, 1),
                "size_bytes": file_size,
                "is_live_photo": is_live,
                "is_android_motion_photo": is_android_motion,
                "live_photo_video_id": live_vid_id or "",
                "live_photo_video_size": live_vid_size,
                "eligible_live_strip": eligible_live_strip,
                "eligible_convert": eligible_convert,
                "is_hdr": is_hdr_video,
                "is_slowmo": is_slowmo,
                "fps": fps_val,
                "duration": asset.get("duration"),
                "is_favorite": bool(asset.get("isFavorite", False)),
                "is_archived": asset.get("visibility") == "archive" or bool(asset.get("isArchived", False)),
                "rating": exif.get("rating"),
                "stack_id": stack_id,
                "is_stacked": bool(stack_id),
                "has_sidecar": bool(asset.get("sidecarPath")),
                "description": str(exif.get("description") or ""),
                "file_created_at": asset.get("fileCreatedAt") or "",
                "file_modified_at": asset.get("fileModifiedAt") or "",
                "local_date_time": asset.get("localDateTime") or "",
                "camera": f"{make_str} {model_str}".strip(),
                "width": exif.get("exifImageWidth") or asset.get("width"),
                "height": exif.get("exifImageHeight") or asset.get("height"),
            }
        )
    return candidates
