from __future__ import annotations

import base64
import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

from backend.config import (
    ExternalSourceConfig,
    ImmichInstanceConfig,
    ImmichUserConfig,
    RootConfig,
)
from backend.database import Database
from backend.duplicates import (
    immich_checksum_to_hex,
    scan_duplicates,
    trash_duplicate_selections,
)
from backend.scan_manager import ScanManager


def _sha1_b64_and_hex(data: bytes) -> tuple[str, str]:
    digest = hashlib.sha1(data).digest()
    return base64.b64encode(digest).decode("ascii"), digest.hex()


async def test_four_way_exact_duplicates_same_and_cross_source_with_hash_cache(
    tmp_path: Path,
) -> None:
    payload = b"identical-photo-binary-content-12345"
    b64_sum, hex_sum = _sha1_b64_and_hex(payload)
    unique_payload = b"unique-photo-content-999"
    uniq_b64, _ = _sha1_b64_and_hex(unique_payload)

    ext_dir = tmp_path / "share"
    ext_dir.mkdir()
    ext_dup = ext_dir / "IMG_DUP.jpg"
    ext_dup.write_bytes(payload)
    ext_uniq = ext_dir / "UNIQUE.jpg"
    ext_uniq.write_bytes(unique_payload)
    ts = datetime(2024, 5, 1, tzinfo=timezone.utc).timestamp()
    os.utime(ext_dup, (ts, ts))
    os.utime(ext_uniq, (ts, ts))

    u1 = ImmichUserConfig(id="u1", name="User 1", user_type="admin", api_key="k1")
    u2 = ImmichUserConfig(id="u2", name="User 2", user_type="standard", api_key="k2")
    inst = ImmichInstanceConfig(
        id="inst1", name="Pi-AMD", server_url="http://immich.local:2283", users=[u1, u2]
    )
    ext = ExternalSourceConfig(
        id="ext1", name="NAS Share", source_type="volume", volume_path=str(ext_dir)
    )
    cfg = RootConfig(immich_instances=[inst], external_sources=[ext])
    db = Database(tmp_path / "dedup.db")

    u1_assets = [
        {
            "id": "u1-a1",
            "type": "IMAGE",
            "originalFileName": "IMG_001.jpg",
            "originalPath": "upload/IMG_001.jpg",
            "checksum": b64_sum,
            "fileCreatedAt": "2024-05-01T10:00:00Z",
            "isFavorite": False,
            "exifInfo": {"fileSizeInByte": len(payload), "exifImageWidth": 4000, "exifImageHeight": 3000},
        },
        {
            "id": "u1-a2",
            "type": "IMAGE",
            "originalFileName": "IMG_001_copy.jpg",
            "originalPath": "upload/IMG_001_copy.jpg",
            "checksum": b64_sum,
            "fileCreatedAt": "2024-05-01T10:00:00Z",
            "isFavorite": True,
            "exifInfo": {"fileSizeInByte": len(payload), "exifImageWidth": 4000, "exifImageHeight": 3000},
        },
        {
            "id": "u1-uniq",
            "type": "IMAGE",
            "originalFileName": "SOLO.jpg",
            "checksum": uniq_b64,
            "exifInfo": {"fileSizeInByte": len(unique_payload)},
        },
    ]
    u2_assets = [
        {
            "id": "u2-a1",
            "type": "IMAGE",
            "originalFileName": "IMG_001.jpg",
            "originalPath": "upload/u2/IMG_001.jpg",
            "checksum": b64_sum,
            "fileCreatedAt": "2024-05-01T10:00:00Z",
            "isFavorite": False,
            "exifInfo": {"fileSizeInByte": len(payload), "exifImageWidth": 4000, "exifImageHeight": 3000},
        }
    ]

    async def _fake_search(self: Any, include_external: bool = False, **_kw: Any) -> list[dict[str, Any]]:
        return u1_assets if self.api_key == "k1" else u2_assets

    assert immich_checksum_to_hex(b64_sum) == hex_sum

    with patch("backend.duplicates.ImmichClient.search_all_assets_for_dedup", new=_fake_search):
        res = await scan_duplicates(
            cfg,
            db,
            tmp_path / ".temp",
            source_keys=["user:u1", "user:u2", "ext:ext1"],
            match_mode="exact",
            scope="all",
        )

        # Two exact groups: 4-way group for `payload` + 2-way group (u1-uniq & ext_uniq)
        assert res["group_count"] == 2
        four_group = next(g for g in res["groups"] if g["copy_count"] == 4)
        assert four_group["has_same_source_dup"] is True
        assert four_group["has_cross_source_dup"] is True
        # Recommended keep is u1-a2 because it has isFavorite=True
        assert four_group["recommended_keep_uid"] == "internal:u1:u1-a2"
        assert four_group["reclaimable_bytes"] == len(payload) * 3

        # Re-scanning with unchanged external files uses cached hashes (0 compute_sha1 calls!)
        with patch("backend.external_source.VolumeBackend.compute_sha1", side_effect=AssertionError("Should use SQLite cache")):
            res_cached = await scan_duplicates(
                cfg,
                db,
                tmp_path / ".temp",
                source_keys=["user:u1", "user:u2", "ext:ext1"],
                match_mode="exact",
            )
            assert res_cached["group_count"] == 2

        # Safety guardrail blocks deleting ALL 4 copies unless allow_delete_all=True
        all_four = four_group["items"]
        try:
            await trash_duplicate_selections(cfg, db, all_four, groups=res["groups"], allow_delete_all=False)
            raise AssertionError("Should refuse deleting all 4 copies")
        except ValueError as exc:
            assert "Safety block" in str(exc)

        # Delete 3 of 4 copies (keeping u1-a2): u1-a1 (same user -> rescue album!), u2-a1, ext_dup
        to_trash = [it for it in all_four if it["uid"] != "internal:u1:u1-a2"]
        with (
            patch("backend.duplicates.ImmichClient.get_asset_albums", new=AsyncMock(return_value=[{"id": "alb-vacation"}])),
            patch("backend.duplicates.ImmichClient.add_asset_to_album", new=AsyncMock()) as mock_add_alb,
            patch("backend.duplicates.ImmichClient.trash_assets", new=AsyncMock()) as mock_trash,
        ):
            t_res = await trash_duplicate_selections(
                cfg, db, to_trash, groups=res["groups"], rescue_metadata=True
            )
            assert t_res["ok"] is True
            assert t_res["trashed_count"] == 3
            assert t_res["rescued_count"] == 1
            mock_add_alb.assert_awaited_once_with("alb-vacation", "u1-a2")
            assert mock_trash.await_count == 2  # u1 and u2
            assert not ext_dup.exists()
            assert (ext_dir / "_ImmichSlim_Trash" / "IMG_DUP.jpg").exists()

            # ScanManager prunes trashed UIDs cleanly
            mgr = ScanManager(db=db)
            mgr.states["duplicates"].candidates = res["groups"]
            await mgr.remove_duplicate_uids(t_res["trashed_uids"])
            # 4-way group now has only 1 survivor left -> removed from duplicate groups; 2-way unique group remains
            assert len(mgr.states["duplicates"].candidates) == 1
    db.close()


async def test_smart_near_duplicate_detection_photos_and_videos(tmp_path: Path) -> None:
    ext_dir = tmp_path / "media"
    ext_dir.mkdir()

    # Two visually identical photos in different formats & sizes (.png vs .jpg)
    img = Image.new("RGB", (160, 120), color=(20, 40, 80))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 140, 100], fill=(240, 200, 60))
    draw.ellipse([50, 35, 110, 85], fill=(200, 50, 70))

    p_png = ext_dir / "BEACH.png"
    p_jpg = ext_dir / "BEACH.jpg"
    img.save(p_png, format="PNG")
    img.save(p_jpg, format="JPEG", quality=75)

    # Matching video pair: TRIP.MOV + TRIP_h265.mp4
    v1 = ext_dir / "TRIP.MOV"
    v2 = ext_dir / "TRIP_h265.mp4"
    v1.write_bytes(b"orig-mov")
    v2.write_bytes(b"h265-mp4")

    ts = datetime(2024, 6, 15, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    for f in (p_png, p_jpg, v1, v2):
        os.utime(f, (ts, ts))

    ext = ExternalSourceConfig(id="ext_smart", name="SmartShare", source_type="volume", volume_path=str(ext_dir))
    cfg = RootConfig(external_sources=[ext])
    db = Database(tmp_path / "smart.db")

    with patch("backend.duplicates.probe_media", side_effect=RuntimeError("skip ffprobe on dummy bytes")):
        res = await scan_duplicates(
            cfg,
            db,
            tmp_path / ".temp",
            source_keys=["ext:ext_smart"],
            match_mode="smart",
            scope="all",
        )

    assert res["group_count"] == 2
    photo_grp = next(g for g in res["groups"] if g["media_type"] == "photo")
    video_grp = next(g for g in res["groups"] if g["media_type"] == "video")
    assert photo_grp["match_type"] == "smart"
    assert photo_grp["similarity"] >= 90
    assert {it["filename"] for it in photo_grp["items"]} == {"BEACH.png", "BEACH.jpg"}
    assert {it["filename"] for it in video_grp["items"]} == {"TRIP.MOV", "TRIP_h265.mp4"}
    db.close()


async def test_fast_metadata_mode_zero_hashing_and_per_group_verify(tmp_path: Path) -> None:
    from backend.duplicates import verify_duplicate_group_sha1

    ext_dir = tmp_path / "fast_share"
    ext_dir.mkdir()
    same_bytes = b"same-content-bytes-12345"

    # 1. Same name + same size
    f_ext = ext_dir / "VACATION.jpg"
    f_ext.write_bytes(same_bytes)

    # 2. Same base name + _h265 suffix
    v_orig = ext_dir / "CLIP.MOV"
    v_opt = ext_dir / "CLIP_h265.mp4"
    v_orig.write_bytes(b"orig-mov-bigger")
    v_opt.write_bytes(b"h265-smaller")

    # 3. Same base name + different extension (BEACH.jpg vs BEACH.heic) with >24h date gap -> date warning
    p_jpg = ext_dir / "BEACH.jpg"
    p_heic = ext_dir / "BEACH.heic"
    p_jpg.write_bytes(b"beach-jpg-bytes")
    p_heic.write_bytes(b"beach-heic-bytes")

    # 4. iOS Live Photo pair (IMG_LIVE.HEIC [photo] + IMG_LIVE.MOV [video]) must NOT be flagged!
    live_still = ext_dir / "IMG_LIVE.HEIC"
    live_mov = ext_dir / "IMG_LIVE.MOV"
    live_still.write_bytes(b"live-heic")
    live_mov.write_bytes(b"live-mov")

    ts1 = datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp()
    ts_old = datetime(2023, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp()
    for f in (f_ext, v_orig, v_opt, p_jpg, live_still, live_mov):
        os.utime(f, (ts1, ts1))
    os.utime(p_heic, (ts_old, ts_old))

    u1 = ImmichUserConfig(id="u1", name="User 1", user_type="admin", api_key="k1")
    inst = ImmichInstanceConfig(id="inst1", name="Pi", server_url="http://immich.local:2283", users=[u1])
    ext = ExternalSourceConfig(id="ext_fast", name="FastShare", source_type="volume", volume_path=str(ext_dir))
    cfg = RootConfig(immich_instances=[inst], external_sources=[ext])
    db = Database(tmp_path / "fast.db")

    b64_same, _ = _sha1_b64_and_hex(same_bytes)
    u1_assets = [
        {
            "id": "u1-vac",
            "type": "IMAGE",
            "originalFileName": "VACATION.jpg",
            "checksum": b64_same,
            "fileCreatedAt": "2024-01-01T12:00:00Z",
            "exifInfo": {"fileSizeInByte": len(same_bytes)},
        }
    ]

    with (
        patch("backend.duplicates.ImmichClient.search_all_assets_for_dedup", new=AsyncMock(return_value=u1_assets)),
        patch("backend.external_source.VolumeBackend.compute_sha1", side_effect=AssertionError("Must not hash during metadata scan")),
    ):
        res = await scan_duplicates(
            cfg,
            db,
            tmp_path / ".temp",
            source_keys=["user:u1", "ext:ext_fast"],
            match_mode="metadata",
            match_same_name_size=True,
            match_optimized_suffix=True,
            match_diff_extension=True,
        )

    assert res["group_count"] == 3  # VACATION, CLIP/_h265, BEACH; Live Photo pair is NOT flagged
    vac_grp = next(g for g in res["groups"] if g["items"][0]["filename"] == "VACATION.jpg")
    beach_grp = next(g for g in res["groups"] if g["items"][0]["norm_stem"] == "beach")
    assert vac_grp["match_type"] == "metadata"
    assert "Dates differ" in beach_grp["date_mismatch_warning"]

    # On-demand SHA-1 verification for a single group works cleanly
    ver = await verify_duplicate_group_sha1(cfg, db, vac_grp)
    assert ver["ok"] is True
    assert ver["all_match"] is True
    assert "100% SHA-1 Byte Match" in ver["detail"]
    db.close()


async def test_library_id_external_assets_excluded_by_default(tmp_path: Path) -> None:
    from backend.immich_client import is_internal_asset

    assert is_internal_asset({"id": "1", "isExternal": None, "libraryId": None}) is True
    assert is_internal_asset({"id": "2", "isExternal": None, "libraryId": "22590f3a-ext-lib"}) is False

    ext_dir = tmp_path / "samba"
    ext_dir.mkdir()
    f = ext_dir / "SHARED_PHOTO.heic"
    f.write_bytes(b"shared-heic-bytes")
    ts = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
    os.utime(f, (ts, ts))

    u1 = ImmichUserConfig(id="u1", name="Admin", user_type="admin", api_key="k1")
    inst = ImmichInstanceConfig(id="inst1", name="Pi", server_url="http://immich.local:2283", users=[u1])
    ext = ExternalSourceConfig(id="ext1", name="Samba", source_type="volume", volume_path=str(ext_dir))
    cfg = RootConfig(immich_instances=[inst], external_sources=[ext])
    db = Database(tmp_path / "libid.db")

    immich_ext_asset = {
        "id": "immich-ext-1",
        "type": "IMAGE",
        "originalFileName": "SHARED_PHOTO.heic",
        "originalPath": "/usr/src/app/external/SHARED_PHOTO.heic",
        "isExternal": None,
        "libraryId": "22590f3a-e820-4ed2-bb3f-abfc43cc1415",
        "exifInfo": {"fileSizeInByte": len(b"shared-heic-bytes")},
    }

    with patch(
        "backend.duplicates.ImmichClient.search_all_assets_for_dedup",
        new=AsyncMock(
            side_effect=lambda include_external=False, **_kw: [immich_ext_asset] if include_external else []
        ),
    ):
        res_default = await scan_duplicates(
            cfg,
            db,
            tmp_path / ".temp",
            source_keys=["user:u1", "ext:ext1"],
            match_mode="metadata",
            include_immich_external=False,
        )
        assert res_default["group_count"] == 0

        res_inc = await scan_duplicates(
            cfg,
            db,
            tmp_path / ".temp",
            source_keys=["user:u1", "ext:ext1"],
            match_mode="metadata",
            include_immich_external=True,
        )
        assert res_inc["group_count"] == 1
        imm_item = next(i for i in res_inc["groups"][0]["items"] if i["source_kind"] == "internal")
        assert imm_item["is_external_indexed"] is True
    db.close()
