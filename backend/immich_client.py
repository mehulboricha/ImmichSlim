"""Immich REST API client for Mode 1 (Multi-User Internal Library) & External Scan triggers."""

from __future__ import annotations

import mimetypes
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
    """Strict internal-only filter: exclude external library assets (isExternal or libraryId), trashed, or offline."""
    if asset.get("isExternal") is True:
        return False
    if asset.get("libraryId"):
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

    async def test_connection(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            me_resp = await client.get(f"{self.api_url}/users/me", headers=self._headers())
            me_resp.raise_for_status()
            me = me_resp.json()

            version = "unknown"
            try:
                ver_resp = await client.get(f"{self.api_url}/server/about", headers=self._headers())
                if ver_resp.status_code == 200:
                    version = ver_resp.json().get("version", "unknown")
            except Exception:
                pass

            return {
                "ok": True,
                "user_id": me.get("id", ""),
                "email": me.get("email", ""),
                "name": me.get("name", ""),
                "is_admin": bool(me.get("isAdmin", False)),
                "server_version": version,
            }

    async def search_internal_assets(
        self,
        page_size: int = 250,
        max_pages: int = 40,
    ) -> list[dict[str, Any]]:
        """Paginate POST /api/search/metadata enforcing strict internal-only filter."""
        assets: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(1, max_pages + 1):
                payload = {
                    "isExternal": False,
                    "isTrashed": False,
                    "withExif": True,
                    "page": page,
                    "size": page_size,
                }
                resp = await client.post(
                    f"{self.api_url}/search/metadata",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json()
                items = body.get("assets", {}).get("items", [])
                if not items:
                    break
                for a in items:
                    if is_internal_asset(a):
                        assets.append(a)
                if not body.get("assets", {}).get("nextPage"):
                    break
        return assets

    async def search_all_assets_for_dedup(
        self,
        include_external: bool = False,
        page_size: int = 250,
        max_pages: int = 400,
    ) -> list[dict[str, Any]]:
        """Paginate POST /api/search/metadata across large libraries for duplicate detection."""
        assets: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(1, max_pages + 1):
                payload: dict[str, Any] = {
                    "isTrashed": False,
                    "withExif": True,
                    "page": page,
                    "size": page_size,
                }
                if not include_external:
                    payload["isExternal"] = False
                resp = await client.post(
                    f"{self.api_url}/search/metadata",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json()
                items = body.get("assets", {}).get("items", [])
                if not items:
                    break
                for a in items:
                    if a.get("isTrashed") or a.get("isOffline"):
                        continue
                    if not include_external and not is_internal_asset(a):
                        continue
                    assets.append(a)
                if not body.get("assets", {}).get("nextPage"):
                    break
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
                headers=self._headers(),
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
    ) -> dict[str, Any]:
        mime_type, _ = mimetypes.guess_type(str(file_path))
        if not mime_type:
            mime_type = "application/octet-stream"
        stat = file_path.stat()
        device_asset_id = f"immichslim-{file_path.stem}-{stat.st_size}"

        data: dict[str, Any] = {
            "deviceAssetId": device_asset_id,
            "deviceId": "ImmichSlim",
            "fileCreatedAt": file_created_at,
            "fileModifiedAt": file_modified_at,
            "isFavorite": str(is_favorite).lower(),
        }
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
            resp.raise_for_status()
            return resp.json()

    async def update_asset(self, asset_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.put(
                f"{self.api_url}/assets/{asset_id}",
                headers=self._headers(),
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
                headers=self._headers(),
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
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(1, max_pages + 1):
                payload = {
                    "isExternal": False,
                    "isTrashed": True,
                    "withDeleted": True,
                    "withExif": True,
                    "page": page,
                    "size": page_size,
                }
                resp = await client.post(
                    f"{self.api_url}/search/metadata",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json()
                items = body.get("assets", {}).get("items", [])
                if not items:
                    break
                for a in items:
                    if a.get("isTrashed") is True and a.get("isExternal") is not True:
                        assets.append(a)
                if not body.get("assets", {}).get("nextPage"):
                    break
        return assets

    async def permanently_delete_assets(self, asset_ids: list[str]) -> None:
        """Permanently delete trashed assets via DELETE /api/assets (force=True)."""
        if not asset_ids:
            return
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                "DELETE",
                f"{self.api_url}/assets",
                headers=self._headers(),
                json={"ids": asset_ids, "force": True},
            )
            resp.raise_for_status()

    async def empty_trash(self) -> None:
        """Empty the user's Immich Trash via POST /api/trash/empty."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{self.api_url}/trash/empty", headers=self._headers())
            resp.raise_for_status()

    async def restore_from_trash(self, asset_ids: list[str]) -> None:
        """Restore previously trashed assets via Immich Trash restore endpoint."""
        if not asset_ids:
            return
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.api_url}/trash/restore/assets",
                headers=self._headers(),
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
        """Query GET /api/jobs to count active + waiting Immich background jobs."""
        async with httpx.AsyncClient(timeout=15.0) as client:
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
                headers=self._headers(),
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
                headers=self._headers(),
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
        if asset.get("deviceId") == "ImmichSlim":
            continue  # Already optimized & uploaded by ImmichSlim

        atype = str(asset.get("type", "")).upper()  # IMAGE | VIDEO
        filename = asset.get("originalFileName") or Path(asset.get("originalPath", "")).name
        age_days = _asset_age_days(asset, now=now)
        exif = asset.get("exifInfo") or {}
        file_size = int(exif.get("fileSizeInByte") or 0)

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
                "is_favorite": bool(asset.get("isFavorite", False)),
                "is_archived": bool(asset.get("isArchived", False)),
                "rating": exif.get("rating"),
                "stack_id": stack_id,
                "is_stacked": bool(stack_id),
                "has_sidecar": bool(asset.get("sidecarPath")),
                "description": exif.get("description") or "",
                "file_created_at": asset.get("fileCreatedAt") or "",
                "file_modified_at": asset.get("fileModifiedAt") or "",
                "local_date_time": asset.get("localDateTime") or "",
                "camera": f"{exif.get('make', '')} {exif.get('model', '')}".strip(),
                "width": exif.get("exifImageWidth"),
                "height": exif.get("exifImageHeight"),
            }
        )
    return candidates
