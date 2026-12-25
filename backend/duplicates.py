"""Multi-Source Duplicate Finder engine (Immich multi-user/instance + SMB/Volume shares)."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from PIL import Image, ImageOps

from backend.config import (
    PHOTO_EXTENSIONS,
    RAW_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ExternalSourceConfig,
    ImmichInstanceConfig,
    ImmichUserConfig,
    RootConfig,
)
from backend.database import Database
from backend.external_source import RemoteFileEntry, VolumeBackend, get_storage_backend
from backend.immich_client import ImmichClient, is_internal_asset
from backend.media_engine import probe_media

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:
    pass

logger = logging.getLogger("immichslim.duplicates")

_SUFFIX_RE = re.compile(
    r"(?:_h265|_av1|_h264|_hevc|_opt|\s*\(\d+\)|\s+copy|-copy)+$",
    re.IGNORECASE,
)


def immich_checksum_to_hex(raw: str | None) -> str:
    """Convert Immich base64 (or hex) SHA-1 checksum into lowercase 40-char hex."""
    val = (raw or "").strip()
    if not val:
        return ""
    if len(val) == 40 and all(c in "0123456789abcdefABCDEF" for c in val):
        return val.lower()
    try:
        decoded = base64.b64decode(val, validate=True)
        if len(decoded) in (16, 20, 32):
            return decoded.hex()
    except Exception:
        pass
    return ""


def parse_immich_duration_sec(raw: Any) -> float | None:
    """Parse Immich duration string like '0:00:12.345000' or numeric seconds."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else None
    text = str(raw).strip()
    if ":" in text:
        parts = text.split(":")
        try:
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            if len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
        except ValueError:
            return None
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        return None


def normalize_stem(filename: str) -> str:
    """Normalize a filename stem for matching converted/re-encoded variants."""
    stem = Path(filename).stem.strip().lower()
    prev = ""
    while stem != prev:
        prev = stem
        stem = _SUFFIX_RE.sub("", stem).strip()
    return stem


def compute_dhash_from_bytes(img_bytes: bytes) -> tuple[str, int, int]:
    """Compute a 64-bit difference hash (16 hex chars) plus (width, height) from image bytes."""
    with Image.open(io.BytesIO(img_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        w, h = img.size
        gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        raw_pixels = gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata()
        pixels = list(raw_pixels)
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            if pixels[offset + col] > pixels[offset + col + 1]:
                bits = (bits << 1) | 1
            else:
                bits = bits << 1
    return f"{bits:016x}", int(w), int(h)


def compute_dhash_from_file(path: Path) -> tuple[str, int, int]:
    return compute_dhash_from_bytes(path.read_bytes())


def dhash_distance(hex_a: str, hex_b: str) -> int:
    if not hex_a or not hex_b:
        return 64
    try:
        return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
    except ValueError:
        return 64


def aspect_ratio_close(w1: int, h1: int, w2: int, h2: int, tol: float = 0.06) -> bool:
    if w1 <= 0 or h1 <= 0 or w2 <= 0 or h2 <= 0:
        return True
    r1 = max(w1, h1) / max(1, min(w1, h1))
    r2 = max(w2, h2) / max(1, min(w2, h2))
    return abs(r1 - r2) / max(r1, r2) <= tol


def score_item_for_keep(item: dict[str, Any]) -> tuple[Any, ...]:
    """Higher tuple = better candidate to keep when auto-selecting duplicates to trash."""
    ext = (item.get("ext") or "").lower()
    src_priority = 1 if item.get("source_kind") == "internal" else 0
    px = int(item.get("width") or 0) * int(item.get("height") or 0)
    is_hdr = 1 if item.get("is_hdr") else 0
    is_fav = 1 if item.get("is_favorite") else 0
    is_arch = 1 if item.get("is_archived") else 0
    modern_ext = 1 if ext in (".heic", ".heif", ".avif", ".mp4", ".mkv") else 0
    optimized = 1 if item.get("is_optimized") else 0
    size_b = int(item.get("size_bytes") or 0)
    # Cleaner/shorter filename breaks ties gently
    clean_name = -len(item.get("filename") or "")
    return (is_fav, is_hdr, px, modern_ext, src_priority, is_arch, optimized, size_b, clean_name)


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


async def _fetch_immich_thumbnail_bytes(user: ImmichUserConfig, asset_id: str) -> bytes | None:
    try:
        content, _ctype = await ImmichClient(user.server_url, user.api_key).fetch_thumbnail(asset_id)
        return content
    except Exception:
        return None


def _resolve_selected_targets(
    cfg: RootConfig,
    source_keys: list[str] | None,
) -> tuple[list[tuple[ImmichInstanceConfig, ImmichUserConfig]], list[ExternalSourceConfig]]:
    wanted = set(source_keys or [])
    users: list[tuple[ImmichInstanceConfig, ImmichUserConfig]] = []
    exts: list[ExternalSourceConfig] = []

    for inst, u in cfg.iter_immich_users():
        key = f"user:{u.id}"
        if not wanted or key in wanted:
            users.append((inst, u))

    for src in cfg.external_sources:
        if not src.enabled:
            continue
        key = f"ext:{src.id}"
        if not wanted or key in wanted:
            exts.append(src)

    return users, exts


async def scan_duplicates(
    cfg: RootConfig,
    db: Database,
    temp_dir: Path,
    *,
    source_keys: list[str] | None = None,
    match_mode: str = "metadata",
    match_same_name_size: bool = True,
    match_optimized_suffix: bool = True,
    match_diff_extension: bool = False,
    scope: str = "all",
    include_immich_external: bool = False,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """
    Scan selected Immich users & External sources for duplicate photos and videos.
    Supports N >= 2 duplicates per group (cross-source AND within the same source).

    match_mode:
      - "metadata" (Default, Zero Downloads): matches by Same Name+Size, _h265/optimized suffix variants, and/or Different Extensions.
      - "exact": size-bucketed SHA-1 byte comparison across all selected sources.
      - "smart": SHA-1 + Pillow dHash visual & video duration matching.
    """
    users, exts = _resolve_selected_targets(cfg, source_keys)
    total_targets = len(users) + len(exts)
    if total_targets == 0:
        return {
            "groups": [],
            "group_count": 0,
            "total_duplicate_files": 0,
            "total_reclaimable_bytes": 0,
            "scanned_items": 0,
            "same_source_groups": 0,
            "cross_source_groups": 0,
            "errors": [],
        }

    if match_mode == "immich_ml":
        if progress_cb:
            await progress_cb("Immich ML Duplicates", f"Fetching server-side ML duplicate groups from {len(users)} Immich user(s)...")
        ml_errors: list[dict[str, str]] = []
        groups: list[dict[str, Any]] = []
        total_dup_files = 0
        total_reclaimable = 0
        scanned_items = 0
        for inst, u in users:
            u_srv = u.server_url or inst.server_url
            try:
                client = ImmichClient(u_srv, u.api_key)
                ml_groups = await client.list_ml_duplicates()
                for g_idx, g in enumerate(ml_groups, 1):
                    raw_assets = g.get("assets") or []
                    members: list[dict[str, Any]] = []
                    for a in raw_assets:
                        if a.get("isTrashed") or a.get("isOffline"):
                            continue
                        if str(a.get("visibility") or "").lower() == "locked":
                            continue
                        if not include_immich_external and not is_internal_asset(a):
                            continue
                        exif = a.get("exifInfo") or {}
                        aid = str(a.get("id") or "")
                        if not aid:
                            continue
                        fn = str(a.get("originalFileName") or f"{aid}.jpg")
                        sz = int(exif.get("fileSizeInByte") or 0)
                        w = int(exif.get("exifImageWidth") or 0)
                        h = int(exif.get("exifImageHeight") or 0)
                        mtype = "video" if str(a.get("type", "")).upper() == "VIDEO" else "photo"
                        members.append(
                            {
                                "uid": f"immich:{u.id}:{aid}",
                                "source_type": "immich",
                                "source_key": f"immich:{u.id}",
                                "source_id": u.id,
                                "source_name": u.name,
                                "source_label": f"Immich · {u.name}",
                                "asset_id": aid,
                                "filename": fn,
                                "rel_path": str(a.get("originalPath") or fn),
                                "media_type": mtype,
                                "size_bytes": sz,
                                "width": w,
                                "height": h,
                                "resolution": f"{w}x{h}" if w and h else "",
                                "duration_sec": 0.0,
                                "codec": "",
                                "created_at": str(exif.get("dateTimeOriginal") or a.get("fileCreatedAt") or ""),
                                "is_favorite": bool(a.get("isFavorite", False)),
                                "sha1_hex": "",
                                "thumbnail_url": f"/api/immich/thumbnail?user_id={u.id}&asset_id={aid}",
                                "is_immich_external": not is_internal_asset(a),
                            }
                        )
                    if len(members) >= 2:
                        scanned_items += len(members)
                        ranked = sorted(members, key=score_item_for_keep, reverse=True)
                        rec_uid = ranked[0]["uid"]
                        reclaim = sum(int(m.get("size_bytes") or 0) for m in ranked[1:])
                        total_dup_files += len(ranked)
                        total_reclaimable += reclaim
                        groups.append(
                            {
                                "group_id": str(g.get("duplicateId") or f"ml-{u.id}-{g_idx}"),
                                "match_type": "immich_ml",
                                "match_reason": "Immich Server-Side CLIP / ML Duplicate",
                                "similarity": 98,
                                "scope": "same_source",
                                "count": len(ranked),
                                "recommended_keep_uid": rec_uid,
                                "reclaimable_bytes": reclaim,
                                "date_warning": "",
                                "items": ranked,
                            }
                        )
            except Exception as exc:
                ml_errors.append({"source": u.name, "error": str(exc)})
        return {
            "groups": groups,
            "group_count": len(groups),
            "total_duplicate_files": total_dup_files,
            "total_reclaimable_bytes": total_reclaimable,
            "scanned_items": scanned_items,
            "same_source_groups": len(groups),
            "cross_source_groups": 0,
            "errors": ml_errors,
        }

    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    user_map: dict[str, ImmichUserConfig] = {}
    ext_map: dict[str, ExternalSourceConfig] = {}
    ext_caches: dict[str, dict[str, dict[str, Any]]] = {}
    completed = 0

    async def _report(target_label: str, msg: str, inst_id: str = "", inst_name: str = "") -> None:
        if progress_cb:
            await progress_cb(
                {
                    "total_targets": total_targets,
                    "completed_targets": completed,
                    "current_target": target_label,
                    "current_instance_id": inst_id,
                    "current_instance_name": inst_name,
                    "message": msg,
                }
            )

    # 1A. Collect Immich internal assets (uses existing checksum + fileSizeInByte, zero downloads)
    for inst, u in users:
        label = f"{inst.name} · {u.name}"
        user_map[u.id] = u
        await _report(label, f"Indexing Immich library for {label}...", inst.id, inst.name)
        try:
            client = ImmichClient(u.server_url, u.api_key)
            raw_assets = await client.search_all_assets_for_dedup(
                include_external=include_immich_external
            )
            for a in raw_assets:
                if a.get("isTrashed") or a.get("isOffline"):
                    continue
                if not include_immich_external and not is_internal_asset(a):
                    continue
                atype = str(a.get("type", "")).upper()
                if atype not in ("IMAGE", "VIDEO"):
                    continue
                aid = a.get("id", "")
                if not aid:
                    continue
                media_type = "video" if atype == "VIDEO" else "photo"
                exif = a.get("exifInfo") or {}
                size_bytes = int(exif.get("fileSizeInByte") or 0)
                filename = a.get("originalFileName") or Path(a.get("originalPath", "")).name
                ext_s = Path(filename).suffix.lower()
                w = int(exif.get("exifImageWidth") or a.get("width") or 0)
                h = int(exif.get("exifImageHeight") or a.get("height") or 0)
                colorspace = str(exif.get("colorSpace") or "").lower()
                is_hdr = media_type == "video" and (
                    "bt2020" in colorspace or "hlg" in colorspace or "pq" in colorspace
                )
                created_at = str(
                    a.get("localDateTime")
                    or a.get("fileCreatedAt")
                    or a.get("createdAt")
                    or ""
                )
                items.append(
                    {
                        "uid": f"internal:{u.id}:{aid}",
                        "source_key": f"user:{u.id}",
                        "source_kind": "internal",
                        "source_label": label,
                        "instance_id": inst.id,
                        "instance_name": inst.name,
                        "user_id": u.id,
                        "user_name": u.name,
                        "source_id": "",
                        "source_name": "",
                        "item_id": aid,
                        "filename": filename,
                        "path": a.get("originalPath") or filename,
                        "media_type": media_type,
                        "ext": ext_s,
                        "norm_stem": normalize_stem(filename),
                        "size_bytes": size_bytes,
                        "width": w,
                        "height": h,
                        "duration_sec": parse_immich_duration_sec(a.get("duration")),
                        "created_at": created_at,
                        "sha1_hex": immich_checksum_to_hex(a.get("checksum")),
                        "dhash_hex": "",
                        "is_favorite": bool(a.get("isFavorite", False)),
                        "is_archived": a.get("visibility") == "archive" or bool(a.get("isArchived", False)),
                        "is_hdr": is_hdr,
                        "is_live_photo": bool(a.get("livePhotoVideoId")),
                        "is_optimized": (
                            a.get("deviceId") == "ImmichSlim"
                            or any(s in Path(filename).stem.lower() for s in ("_h265", "_av1", "_hevc"))
                        ),
                        "is_external_indexed": bool(a.get("isExternal") or a.get("libraryId")),
                        "thumbnail_url": f"/api/internal/thumbnail/{u.id}/{aid}",
                    }
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors.append({"source": label, "error": str(exc)})
        completed += 1
        await _report(label, f"Indexed {label} ({len(items)} items so far)", inst.id, inst.name)

    # 1B. Walk selected External sources
    loop = asyncio.get_running_loop()
    for src in exts:
        ext_map[src.id] = src
        ext_caches[src.id] = db.get_cached_file_hashes(src.id)
        label = f"External · {src.name}"
        await _report(label, f"Scanning directory tree on {src.name}...")
        try:
            backend = get_storage_backend(src)
            entries: list[RemoteFileEntry] = await loop.run_in_executor(
                None, backend.walk_files, src.exclusions
            )
            cache_for_src = ext_caches[src.id]
            for entry in entries:
                ext_s = Path(entry.name).suffix.lower()
                if ext_s in PHOTO_EXTENSIONS or ext_s in RAW_EXTENSIONS:
                    media_type = "photo"
                elif ext_s in VIDEO_EXTENSIONS:
                    media_type = "video"
                else:
                    continue
                cached = cache_for_src.get(entry.rel_path)
                sha1_hex = ""
                dhash_hex = ""
                dur: float | None = None
                w = 0
                h = 0
                if (
                    cached is not None
                    and cached["size_bytes"] == entry.size_bytes
                    and abs(cached["mtime"] - entry.mtime) < 0.05
                ):
                    sha1_hex = cached["sha1_hex"]
                    dhash_hex = cached["dhash_hex"]
                    dur = cached["duration_sec"]
                    w = cached["width"]
                    h = cached["height"]

                created_iso = datetime.fromtimestamp(entry.mtime, tz=timezone.utc).isoformat()
                items.append(
                    {
                        "uid": f"external:{src.id}:{entry.rel_path}",
                        "source_key": f"ext:{src.id}",
                        "source_kind": "external",
                        "source_label": label,
                        "instance_id": "",
                        "instance_name": "",
                        "user_id": "",
                        "user_name": "",
                        "source_id": src.id,
                        "source_name": src.name,
                        "item_id": entry.rel_path,
                        "filename": entry.name,
                        "path": entry.rel_path,
                        "media_type": media_type,
                        "ext": ext_s,
                        "norm_stem": normalize_stem(entry.name),
                        "size_bytes": entry.size_bytes,
                        "mtime": entry.mtime,
                        "width": w,
                        "height": h,
                        "duration_sec": dur,
                        "created_at": created_iso,
                        "sha1_hex": sha1_hex,
                        "dhash_hex": dhash_hex,
                        "is_favorite": False,
                        "is_archived": False,
                        "is_hdr": False,
                        "is_live_photo": False,
                        "is_optimized": any(
                            s in Path(entry.name).stem.lower() for s in ("_h265", "_av1", "_hevc")
                        ),
                        "is_external_indexed": False,
                        "thumbnail_url": (
                            f"/api/external/thumbnail?source_id={quote(src.id)}&rel_path={quote(entry.rel_path)}"
                        ),
                    }
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors.append({"source": label, "error": str(exc)})
        completed += 1
        await _report(label, f"Scanned {src.name} ({len(items)} total items indexed)")

    if not items:
        return {
            "groups": [],
            "group_count": 0,
            "total_duplicate_files": 0,
            "total_reclaimable_bytes": 0,
            "scanned_items": 0,
            "same_source_groups": 0,
            "cross_source_groups": 0,
            "errors": errors,
        }

    n = len(items)
    uf = _UnionFind(n)
    pair_reasons: dict[tuple[int, int], str] = {}
    pair_similarities: dict[tuple[int, int], int] = {}

    if match_mode == "metadata":
        await _report("Metadata Match", f"Matching {n} indexed item(s) by filename, size & variant rules...")
        if match_same_name_size:
            by_name_size: dict[tuple[str, str, int], list[int]] = defaultdict(list)
            for idx, it in enumerate(items):
                sb = int(it.get("size_bytes") or 0)
                fn = (it.get("filename") or "").strip().lower()
                if sb > 0 and fn:
                    by_name_size[(it["media_type"], fn, sb)].append(idx)
            for _k, idxs in by_name_size.items():
                if len(idxs) >= 2:
                    head = idxs[0]
                    for other in idxs[1:]:
                        uf.union(head, other)
                        pair = (min(head, other), max(head, other))
                        pair_reasons[pair] = "name_size"

        if match_optimized_suffix or match_diff_extension:
            opt_suffix_re = re.compile(r"(?:_h265|_av1|_h264|_hevc|_opt)$", re.IGNORECASE)
            by_norm_stem: dict[tuple[str, str], list[int]] = defaultdict(list)
            for idx, it in enumerate(items):
                ns = it.get("norm_stem") or ""
                if ns:
                    by_norm_stem[(it["media_type"], ns)].append(idx)

            for _k, idxs in by_norm_stem.items():
                if len(idxs) < 2 or len(idxs) > 40:
                    continue
                for i_pos in range(len(idxs)):
                    a_idx = idxs[i_pos]
                    ia = items[a_idx]
                    stem_a = Path(ia["filename"]).stem.lower()
                    has_opt_a = bool(opt_suffix_re.search(stem_a))
                    for j_pos in range(i_pos + 1, len(idxs)):
                        b_idx = idxs[j_pos]
                        if uf.find(a_idx) == uf.find(b_idx):
                            continue
                        ib = items[b_idx]
                        stem_b = Path(ib["filename"]).stem.lower()
                        has_opt_b = bool(opt_suffix_re.search(stem_b))
                        is_opt_variant = has_opt_a != has_opt_b or (has_opt_a and has_opt_b)
                        is_diff_ext = (ia["ext"] or "") != (ib["ext"] or "")
                        pair = (min(a_idx, b_idx), max(a_idx, b_idx))
                        if match_optimized_suffix and is_opt_variant:
                            uf.union(a_idx, b_idx)
                            pair_reasons.setdefault(pair, "optimized_variant")
                        elif match_diff_extension and is_diff_ext:
                            uf.union(a_idx, b_idx)
                            pair_reasons.setdefault(pair, "diff_extension")
    else:
        # 2. Fast Size-Bucketed Exact SHA-1 Hashing (only hash external files whose size collides with another file)
        by_size: dict[int, list[int]] = defaultdict(list)
        for idx, it in enumerate(items):
            sb = int(it.get("size_bytes") or 0)
            if sb > 0:
                by_size[sb].append(idx)

        external_to_hash: dict[str, list[int]] = defaultdict(list)
        for _sb, idxs in by_size.items():
            if len(idxs) < 2:
                continue
            for idx in idxs:
                it = items[idx]
                if it["source_kind"] == "external" and not it["sha1_hex"]:
                    external_to_hash[it["source_id"]].append(idx)

        pending_cache_updates: dict[str, list[dict[str, Any]]] = defaultdict(list)
        total_to_hash = sum(len(v) for v in external_to_hash.values())
        hashed_done = 0
        for sid, idxs in external_to_hash.items():
            src_cfg = ext_map.get(sid)
            if not src_cfg:
                continue
            backend = get_storage_backend(src_cfg)
            await _report(src_cfg.name, f"Computing SHA-1 for {len(idxs)} size-matching file(s) in {src_cfg.name}...")
            for idx in idxs:
                it = items[idx]
                try:
                    sha1 = await loop.run_in_executor(None, backend.compute_sha1, it["item_id"])
                    it["sha1_hex"] = sha1
                    pending_cache_updates[sid].append(
                        {
                            "rel_path": it["item_id"],
                            "size_bytes": it["size_bytes"],
                            "mtime": it.get("mtime", 0.0),
                            "sha1_hex": sha1,
                            "dhash_hex": it.get("dhash_hex", ""),
                            "duration_sec": it.get("duration_sec"),
                            "width": it.get("width", 0),
                            "height": it.get("height", 0),
                        }
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("SHA-1 hash skipped for %s: %s", it["path"], exc)
                hashed_done += 1
                if hashed_done % 25 == 0 and total_to_hash > 0:
                    await _report(
                        src_cfg.name,
                        f"Hashed {hashed_done}/{total_to_hash} size-matching external files...",
                    )

        for sid, cache_rows in pending_cache_updates.items():
            db.upsert_file_hashes(sid, cache_rows)

        # Exact SHA-1 Union-Find
        exact_groups_map: dict[tuple[str, str], list[int]] = defaultdict(list)
        for idx, it in enumerate(items):
            sha = it.get("sha1_hex") or ""
            if sha:
                exact_groups_map[(it["media_type"], sha)].append(idx)

        for _k, idxs in exact_groups_map.items():
            if len(idxs) >= 2:
                head = idxs[0]
                for other in idxs[1:]:
                    uf.union(head, other)

    # 3. Optional Smart Near-Duplicate Detection (re-encoded / JPG vs HEIC / _h265 vs MOV)
    if match_mode == "smart":
        await _report("Smart Match", "Analyzing near-duplicate filenames, timestamps & visuals...")
        photo_buckets: dict[tuple[str, str], list[int]] = defaultdict(list)
        video_buckets: dict[tuple[str, str], list[int]] = defaultdict(list)

        for idx, it in enumerate(items):
            stem = it.get("norm_stem") or ""
            created = str(it.get("created_at") or "")
            minute_key = created[:16] if len(created) >= 16 else ""
            if it["media_type"] == "photo":
                if stem:
                    photo_buckets[("stem", stem)].append(idx)
                if minute_key:
                    photo_buckets[("min", minute_key)].append(idx)
            else:
                if stem:
                    video_buckets[("stem", stem)].append(idx)
                if minute_key:
                    video_buckets[("min", minute_key)].append(idx)

        async def _ensure_photo_dhash(idx: int) -> str:
            it = items[idx]
            if it.get("dhash_hex"):
                return str(it["dhash_hex"])
            dhash = ""
            w = int(it.get("width") or 0)
            h = int(it.get("height") or 0)
            if it["source_kind"] == "internal":
                u = user_map.get(it["user_id"])
                if u:
                    raw_bytes = await _fetch_immich_thumbnail_bytes(u, it["item_id"])
                    if raw_bytes:
                        try:
                            dhash, tw, th = await loop.run_in_executor(
                                None, compute_dhash_from_bytes, raw_bytes
                            )
                            if w == 0:
                                w, h = tw, th
                        except Exception:
                            pass
            else:
                src_cfg = ext_map.get(it["source_id"])
                if src_cfg and it.get("ext") not in RAW_EXTENSIONS:
                    backend = get_storage_backend(src_cfg)
                    try:
                        if isinstance(backend, VolumeBackend):
                            dhash, w, h = await loop.run_in_executor(
                                None, compute_dhash_from_file, backend._resolve_rel(it["item_id"])
                            )
                        else:
                            with _temp_file_scope(temp_dir, it["filename"]) as tmp_p:
                                await loop.run_in_executor(None, backend.copy_to_temp, it["item_id"], tmp_p)
                                dhash, w, h = await loop.run_in_executor(None, compute_dhash_from_file, tmp_p)
                    except Exception:
                        pass
                    if dhash:
                        db.upsert_file_hashes(
                            src_cfg.id,
                            [
                                {
                                    "rel_path": it["item_id"],
                                    "size_bytes": it["size_bytes"],
                                    "mtime": it.get("mtime", 0.0),
                                    "sha1_hex": it.get("sha1_hex", ""),
                                    "dhash_hex": dhash,
                                    "duration_sec": it.get("duration_sec"),
                                    "width": w,
                                    "height": h,
                                }
                            ],
                        )
            it["dhash_hex"] = dhash
            if not it["width"] and w:
                it["width"] = w
                it["height"] = h
            return dhash

        async def _ensure_video_duration(idx: int) -> float | None:
            it = items[idx]
            if it.get("duration_sec") is not None:
                return float(it["duration_sec"])
            if it["source_kind"] != "external":
                return None
            src_cfg = ext_map.get(it["source_id"])
            if not src_cfg:
                return None
            backend = get_storage_backend(src_cfg)
            dur: float | None = None
            try:
                if isinstance(backend, VolumeBackend):
                    pr = await loop.run_in_executor(None, probe_media, backend._resolve_rel(it["item_id"]))
                    dur = pr.duration_sec
                    if not it["width"] and pr.width:
                        it["width"], it["height"] = pr.width, pr.height
                else:
                    with _temp_file_scope(temp_dir, it["filename"]) as tmp_p:
                        await loop.run_in_executor(None, backend.copy_to_temp, it["item_id"], tmp_p)
                        pr = await loop.run_in_executor(None, probe_media, tmp_p)
                        dur = pr.duration_sec
                        if not it["width"] and pr.width:
                            it["width"], it["height"] = pr.width, pr.height
            except Exception:
                dur = None
            it["duration_sec"] = dur
            if dur is not None:
                db.upsert_file_hashes(
                    src_cfg.id,
                    [
                        {
                            "rel_path": it["item_id"],
                            "size_bytes": it["size_bytes"],
                            "mtime": it.get("mtime", 0.0),
                            "sha1_hex": it.get("sha1_hex", ""),
                            "dhash_hex": "",
                            "duration_sec": dur,
                            "width": it.get("width", 0),
                            "height": it.get("height", 0),
                        }
                    ],
                )
            return dur

        # Process candidate photo buckets
        checked_photo_pairs: set[tuple[int, int]] = set()
        for _bkey, idxs in photo_buckets.items():
            if len(idxs) < 2 or len(idxs) > 40:
                continue
            for i_pos in range(len(idxs)):
                a_idx = idxs[i_pos]
                for j_pos in range(i_pos + 1, len(idxs)):
                    b_idx = idxs[j_pos]
                    if uf.find(a_idx) == uf.find(b_idx):
                        continue
                    pair = (min(a_idx, b_idx), max(a_idx, b_idx))
                    if pair in checked_photo_pairs:
                        continue
                    checked_photo_pairs.add(pair)
                    ia, ib = items[a_idx], items[b_idx]
                    if not aspect_ratio_close(ia["width"], ia["height"], ib["width"], ib["height"]):
                        continue
                    ha = await _ensure_photo_dhash(a_idx)
                    hb = await _ensure_photo_dhash(b_idx)
                    if not ha or not hb:
                        continue
                    dist = dhash_distance(ha, hb)
                    if dist <= 6:
                        sim = round((64 - dist) / 64.0 * 100.0)
                        uf.union(a_idx, b_idx)
                        pair_similarities[pair] = max(pair_similarities.get(pair, 0), sim)

        # Process candidate video buckets
        checked_video_pairs: set[tuple[int, int]] = set()
        for _bkey, idxs in video_buckets.items():
            if len(idxs) < 2 or len(idxs) > 40:
                continue
            for i_pos in range(len(idxs)):
                a_idx = idxs[i_pos]
                for j_pos in range(i_pos + 1, len(idxs)):
                    b_idx = idxs[j_pos]
                    if uf.find(a_idx) == uf.find(b_idx):
                        continue
                    pair = (min(a_idx, b_idx), max(a_idx, b_idx))
                    if pair in checked_video_pairs:
                        continue
                    checked_video_pairs.add(pair)
                    ia, ib = items[a_idx], items[b_idx]
                    same_stem = bool(ia["norm_stem"]) and ia["norm_stem"] == ib["norm_stem"]
                    da = await _ensure_video_duration(a_idx)
                    db_dur = await _ensure_video_duration(b_idx)
                    if da is not None and db_dur is not None:
                        if abs(da - db_dur) <= 1.2 and (same_stem or str(ia["created_at"])[:16] == str(ib["created_at"])[:16]):
                            uf.union(a_idx, b_idx)
                            pair_similarities[pair] = 96
                    elif same_stem and str(ia["created_at"])[:10] == str(ib["created_at"])[:10]:
                        uf.union(a_idx, b_idx)
                        pair_similarities[pair] = 92

    # 4. Assemble groups (handles 2, 3, 4, ..., N duplicates cleanly!)
    components: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        components[uf.find(idx)].append(idx)

    groups: list[dict[str, Any]] = []
    same_source_groups = 0
    cross_source_groups = 0

    for root_idx, member_idxs in components.items():
        if len(member_idxs) < 2:
            continue

        members = [items[i] for i in member_idxs]
        source_counts: dict[str, int] = defaultdict(int)
        source_labels: dict[str, str] = {}
        for m in members:
            source_counts[m["source_key"]] += 1
            source_labels[m["source_key"]] = m["source_label"]

        has_same_source = any(cnt >= 2 for cnt in source_counts.values())
        has_cross_source = len(source_counts) >= 2
        if has_same_source:
            same_source_groups += 1
        if has_cross_source:
            cross_source_groups += 1

        if scope == "same_source" and not has_same_source:
            continue
        if scope == "cross_source" and not has_cross_source:
            continue

        shas = {m.get("sha1_hex") or f"__none_{m['uid']}" for m in members}
        is_exact = len(shas) == 1 and not next(iter(shas)).startswith("__none_")
        sim = 100
        reasons_in_group = {
            pair_reasons[(min(a, b), max(a, b))]
            for p_i, a in enumerate(member_idxs)
            for b in member_idxs[p_i + 1 :]
            if (min(a, b), max(a, b)) in pair_reasons
        }

        if is_exact:
            match_type = "exact"
            match_reason = "Exact identical file (SHA-1 match)"
        elif match_mode == "metadata":
            match_type = "metadata"
            if "optimized_variant" in reasons_in_group:
                match_reason = "Same base name + optimized suffix (_h265 / _av1 / _h264)"
            elif "diff_extension" in reasons_in_group:
                match_reason = "Same base name with different file extension"
            else:
                match_reason = "Same filename & exact byte size"
        else:
            match_type = "smart"
            sims = [
                pair_similarities.get((min(a, b), max(a, b)), 95)
                for p_i, a in enumerate(member_idxs)
                for b in member_idxs[p_i + 1 :]
                if (min(a, b), max(a, b)) in pair_similarities
            ]
            sim = min(sims) if sims else 95
            match_reason = "Near-duplicate variant (visual/duration match)"

        date_warning = ""
        if match_type != "exact" and ("diff_extension" in reasons_in_group or "optimized_variant" in reasons_in_group):
            parsed_dates: list[datetime] = []
            for m in members:
                raw_dt = str(m.get("created_at") or "").strip()
                if raw_dt:
                    try:
                        dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        parsed_dates.append(dt)
                    except ValueError:
                        pass
            if len(parsed_dates) >= 2:
                span_hours = (max(parsed_dates) - min(parsed_dates)).total_seconds() / 3600.0
                if span_hours > 24.0:
                    date_warning = f"Dates differ by {int(span_hours // 24)}d — verify before trashing"

        # Rank items so best candidate to keep appears first
        ranked = sorted(members, key=score_item_for_keep, reverse=True)
        recommended_keep_uid = ranked[0]["uid"]
        keep_size = int(ranked[0].get("size_bytes") or 0)
        total_group_bytes = sum(int(m.get("size_bytes") or 0) for m in ranked)
        reclaimable = max(0, total_group_bytes - keep_size)

        group_id = f"dup-{ranked[0]['sha1_hex'][:12] or root_idx}-{len(ranked)}"
        groups.append(
            {
                "group_id": group_id,
                "media_type": ranked[0]["media_type"],
                "match_type": match_type,
                "similarity": sim,
                "match_reason": match_reason,
                "date_mismatch_warning": date_warning,
                "copy_count": len(ranked),
                "has_same_source_dup": has_same_source,
                "has_cross_source_dup": has_cross_source,
                "source_summary": [
                    {"source_key": sk, "source_label": source_labels[sk], "count": cnt}
                    for sk, cnt in source_counts.items()
                ],
                "recommended_keep_uid": recommended_keep_uid,
                "total_bytes": total_group_bytes,
                "reclaimable_bytes": reclaimable,
                "items": ranked,
            }
        )

    groups.sort(key=lambda g: (g["reclaimable_bytes"], g["copy_count"]), reverse=True)
    total_dup_files = sum(g["copy_count"] for g in groups)
    total_reclaimable = sum(g["reclaimable_bytes"] for g in groups)

    return {
        "groups": groups,
        "group_count": len(groups),
        "total_duplicate_files": total_dup_files,
        "total_reclaimable_bytes": total_reclaimable,
        "scanned_items": len(items),
        "same_source_groups": same_source_groups,
        "cross_source_groups": cross_source_groups,
        "errors": errors,
    }


class _temp_file_scope:
    """Tiny context manager creating an isolated scratch dir inside ./.temp/."""

    def __init__(self, temp_dir: Path, filename: str) -> None:
        import uuid

        self.work_dir = temp_dir / f"dup_{uuid.uuid4().hex[:10]}"
        self.file_path = self.work_dir / Path(filename).name

    def __enter__(self) -> Path:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        return self.file_path

    def __exit__(self, *_args: Any) -> None:
        import shutil

        shutil.rmtree(self.work_dir, ignore_errors=True)


async def trash_duplicate_selections(
    cfg: RootConfig,
    db: Database,
    selections: list[dict[str, Any]],
    *,
    groups: list[dict[str, Any]] | None = None,
    rescue_metadata: bool = True,
    allow_delete_all: bool = False,
) -> dict[str, Any]:
    """
    Safely move selected duplicate items to Immich Trash (internal) or _ImmichSlim_Trash (external).
    Never deletes permanently and enforces the last-surviving-copy guardrail per group unless overridden.
    """
    if not selections:
        return {"ok": True, "trashed_count": 0, "rescued_count": 0, "freed_bytes": 0, "trashed_uids": [], "errors": []}

    selected_uids = {str(s.get("uid") or "") for s in selections if s.get("uid")}

    # Enforce per-group last-surviving-copy guardrail
    surviving_by_uid: dict[str, list[dict[str, Any]]] = {}
    if groups:
        for g in groups:
            g_items = g.get("items") or []
            if not g_items:
                continue
            g_selected = [it for it in g_items if it.get("uid") in selected_uids]
            g_survivors = [it for it in g_items if it.get("uid") not in selected_uids]
            if g_selected and not g_survivors and not allow_delete_all:
                raise ValueError(
                    f"Safety block: all {len(g_items)} copies in group '{g_items[0].get('filename', g.get('group_id'))}' "
                    "are selected for deletion. Keep at least 1 copy or confirm deleting all copies."
                )
            for it in g_selected:
                if it.get("uid"):
                    surviving_by_uid[it["uid"]] = g_survivors

    job_id = db.create_job("duplicates", "Duplicate Finder", "dedup", False, len(selections))
    trashed_uids: list[str] = []
    errors: list[dict[str, str]] = []
    freed_bytes = 0
    rescued_count = 0

    internal_to_trash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ext_backends: dict[str, Any] = {}
    ext_sources = {s.id: s for s in cfg.external_sources}
    loop = asyncio.get_running_loop()

    for sel in selections:
        uid = str(sel.get("uid") or "")
        kind = sel.get("source_kind")
        if kind == "internal":
            internal_to_trash[str(sel.get("user_id") or "")].append(sel)
        elif kind == "external":
            sid = str(sel.get("source_id") or "")
            rel_path = str(sel.get("item_id") or sel.get("path") or "")
            src_cfg = ext_sources.get(sid)
            if not src_cfg:
                errors.append({"uid": uid, "path": rel_path, "error": "External source not found"})
                continue
            backend = ext_backends.setdefault(sid, get_storage_backend(src_cfg))
            try:
                trash_rel = await loop.run_in_executor(None, backend.move_to_mirror_trash, rel_path)
                sz = int(sel.get("size_bytes") or 0)
                freed_bytes += sz
                trashed_uids.append(uid)
                db.record_asset(
                    {
                        "job_id": job_id,
                        "mode": "external",
                        "action_type": "duplicate_trash",
                        "user_or_share": src_cfg.name,
                        "profile_id": "dedup",
                        "original_path": rel_path,
                        "new_path": trash_rel,
                        "original_size": sz,
                        "new_size": 0,
                        "bytes_saved": sz,
                        "status": "success",
                        "dry_run": False,
                    }
                )
            except Exception as exc:
                errors.append({"uid": uid, "path": rel_path, "error": str(exc)})
                db.record_asset(
                    {
                        "job_id": job_id,
                        "mode": "external",
                        "action_type": "duplicate_trash",
                        "user_or_share": src_cfg.name,
                        "profile_id": "dedup",
                        "original_path": rel_path,
                        "status": "failed",
                        "dry_run": False,
                        "error_log": str(exc),
                    }
                )

    for user_id, user_items in internal_to_trash.items():
        found = cfg.find_user(user_id)
        if not found:
            for sel in user_items:
                errors.append({"uid": str(sel.get("uid") or ""), "path": str(sel.get("filename") or ""), "error": "Immich user not found"})
            continue
        _inst, user = found
        client = ImmichClient(user.server_url, user.api_key)

        # Optional metadata rescue (Favorites + Albums -> surviving asset belonging to the SAME user)
        if rescue_metadata:
            for sel in user_items:
                uid = str(sel.get("uid") or "")
                aid = str(sel.get("item_id") or "")
                same_user_survivor = next(
                    (sv for sv in surviving_by_uid.get(uid, []) if sv.get("source_kind") == "internal" and sv.get("user_id") == user_id),
                    None,
                )
                if not same_user_survivor or not aid:
                    continue
                keep_id = str(same_user_survivor.get("item_id") or "")
                if not keep_id or keep_id == aid:
                    continue
                try:
                    if sel.get("is_favorite") and not same_user_survivor.get("is_favorite"):
                        await client.update_asset(keep_id, {"isFavorite": True})
                        same_user_survivor["is_favorite"] = True
                        rescued_count += 1
                    albums = await client.get_asset_albums(aid)
                    for alb in albums:
                        alb_id = alb.get("id")
                        if alb_id:
                            await client.add_asset_to_album(alb_id, keep_id)
                            rescued_count += 1
                except Exception as exc:
                    logger.debug("Album/favorite rescue warning for %s -> %s: %s", aid, keep_id, exc)

        asset_ids = [str(sel.get("item_id") or "") for sel in user_items if sel.get("item_id")]
        if not asset_ids:
            continue
        try:
            await client.trash_assets(asset_ids)
            for sel in user_items:
                uid = str(sel.get("uid") or "")
                sz = int(sel.get("size_bytes") or 0)
                freed_bytes += sz
                trashed_uids.append(uid)
                db.record_asset(
                    {
                        "job_id": job_id,
                        "mode": "internal",
                        "action_type": "duplicate_trash",
                        "user_or_share": user.name,
                        "profile_id": "dedup",
                        "original_id": str(sel.get("item_id") or ""),
                        "original_path": str(sel.get("path") or sel.get("filename") or ""),
                        "original_size": sz,
                        "new_size": 0,
                        "bytes_saved": sz,
                        "status": "success",
                        "dry_run": False,
                    }
                )
        except Exception as exc:
            for sel in user_items:
                errors.append({"uid": str(sel.get("uid") or ""), "path": str(sel.get("filename") or ""), "error": str(exc)})
                db.record_asset(
                    {
                        "job_id": job_id,
                        "mode": "internal",
                        "action_type": "duplicate_trash",
                        "user_or_share": user.name,
                        "profile_id": "dedup",
                        "original_id": str(sel.get("item_id") or ""),
                        "original_path": str(sel.get("path") or sel.get("filename") or ""),
                        "status": "failed",
                        "dry_run": False,
                        "error_log": str(exc),
                    }
                )

    db.update_job(
        job_id,
        status="completed" if not errors else "completed_with_errors",
        processed_items=len(selections),
        succeeded_items=len(trashed_uids),
        failed_items=len(errors),
        bytes_saved=freed_bytes,
        finished_at=datetime.now(timezone.utc).isoformat(),
    )
    return {
        "ok": len(errors) == 0,
        "job_id": job_id,
        "trashed_count": len(trashed_uids),
        "rescued_count": rescued_count,
        "freed_bytes": freed_bytes,
        "trashed_uids": trashed_uids,
        "errors": errors,
    }


async def verify_duplicate_group_sha1(
    cfg: RootConfig,
    db: Database,
    group: dict[str, Any],
) -> dict[str, Any]:
    """Compute/fetch SHA-1 hashes for items in a single duplicate group on demand."""
    items = list(group.get("items") or [])
    if not items:
        return {"ok": False, "all_match": False, "hashes": {}, "detail": "Empty group"}

    ext_sources = {s.id: s for s in cfg.external_sources}
    loop = asyncio.get_running_loop()
    hashes: dict[str, str] = {}

    for it in items:
        uid = str(it.get("uid") or "")
        sha = str(it.get("sha1_hex") or "")
        if not sha and it.get("source_kind") == "external":
            sid = str(it.get("source_id") or "")
            rel_path = str(it.get("item_id") or it.get("path") or "")
            src_cfg = ext_sources.get(sid)
            if src_cfg and rel_path:
                backend = get_storage_backend(src_cfg)
                sha = await loop.run_in_executor(None, backend.compute_sha1, rel_path)
                it["sha1_hex"] = sha
                db.upsert_file_hashes(
                    sid,
                    [
                        {
                            "rel_path": rel_path,
                            "size_bytes": int(it.get("size_bytes") or 0),
                            "mtime": float(it.get("mtime") or 0.0),
                            "sha1_hex": sha,
                            "dhash_hex": str(it.get("dhash_hex") or ""),
                            "duration_sec": it.get("duration_sec"),
                            "width": int(it.get("width") or 0),
                            "height": int(it.get("height") or 0),
                        }
                    ],
                )
        hashes[uid] = sha

    unique_hashes = {h for h in hashes.values() if h}
    all_hashed = all(bool(hashes.get(str(it.get("uid") or ""))) for it in items)
    all_match = all_hashed and len(unique_hashes) == 1
    if all_match:
        detail = f"100% SHA-1 Byte Match ({next(iter(unique_hashes))[:12]}…)"
    elif len(unique_hashes) > 1:
        detail = f"Different file bytes ({len(unique_hashes)} distinct SHA-1 hashes — expected if re-encoded)"
    else:
        detail = "Could not compute SHA-1 for all copies"

    return {"ok": True, "all_match": all_match, "hashes": hashes, "detail": detail}
