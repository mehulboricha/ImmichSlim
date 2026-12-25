"""Comprehensive tests for ImmichSlim v1.2.0 (Immich v4 compatibility, media safety, performance, and security)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from backend.auth import LoginRateLimiter
from backend.config import RootConfig, VideoConversionOptions
from backend.database import Database
from backend.duplicates import scan_duplicates
from backend.immich_client import (
    ImmichClient,
    format_immich_error,
    is_immichslim_optimized_asset,
    is_internal_asset,
    parse_immich_version,
)
from backend.media_engine import (
    ExifToolRunner,
    MediaProbe,
    VerificationResult,
    build_video_ffmpeg_command,
    detect_hdr_gain_map_photo,
    should_skip_bitrate_pre_download,
    should_skip_video_smart,
    verify_converted_media,
)
from backend.power_guard import PowerGuard
from backend.preflight import check_preflight
from backend.temp_manager import TempManager


def test_immich_v4_version_and_asset_helpers() -> None:
    assert parse_immich_version("v4.0.1") == (4, 0, 1)
    assert parse_immich_version("v2.3.1") == (2, 3, 1)
    assert parse_immich_version("invalid") == (0, 0, 0)

    # Locked folder hard-skip
    assert is_internal_asset({"isExternal": False, "visibility": "locked"}) is False
    assert is_internal_asset({"isExternal": False, "visibility": "timeline"}) is True

    # Loop-prevention check: v4 metadata.immichslim.optimized + legacy deviceId
    assert is_immichslim_optimized_asset({"metadata": {"immichslim": {"optimized": True}}}) is True
    assert is_immichslim_optimized_asset({"deviceId": "ImmichSlim"}) is True
    assert is_immichslim_optimized_asset({"deviceId": "iPhone"}) is False

    # ValidationIssueDto error parsing
    resp = httpx.Response(
        400,
        json={"message": "Bad Request", "errors": [{"path": ["duration"], "message": "Expected number"}]},
    )
    msg = format_immich_error(resp)
    assert "Bad Request" in msg
    assert "duration: Expected number" in msg


@pytest.mark.asyncio
async def test_immich_v4_client_endpoints_and_fallbacks(tmp_path: Path) -> None:
    sample = tmp_path / "clip.mp4"
    sample.write_bytes(b"fake-video-bytes")

    client = ImmichClient("http://immich.local", "secret-key")
    client._server_version = "v4.0.1"
    client._major_version = 4

    captured: list[tuple[str, str, dict]] = []

    def _resp(method: str, url: str, status: int, body: object) -> httpx.Response:
        return httpx.Response(status, json=body, request=httpx.Request(method, url))

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, data=None, files=None, json=None):
            captured.append(("POST", url, data or json or {}))
            if url.endswith("/assets"):
                return _resp("POST", url, 201, {"id": "new-v4-id"})
            if url.endswith("/search/metadata") and "cursor" in (json or {}):
                return _resp("POST", url, 200, {"assets": {"items": [{"id": "a1", "visibility": "timeline"}], "cursor": None}})
            return _resp("POST", url, 200, {})

        async def put(self, url, headers=None, json=None):
            captured.append(("PUT", url, json or {}))
            if url.endswith("/assets/copy"):
                return _resp("PUT", url, 404, {"message": "Not Found"})
            return _resp("PUT", url, 200, {})

        async def patch(self, url, headers=None, json=None):
            captured.append(("PATCH", url, json or {}))
            return _resp("PATCH", url, 405, {"message": "Method Not Allowed"})

        async def get(self, url, headers=None):
            captured.append(("GET", url, {}))
            if url.endswith("/server/about"):
                return _resp("GET", url, 200, {"version": "v4.0.1"})
            if url.endswith("/queues"):
                return _resp("GET", url, 200, [{"name": "thumbnail", "statistics": {"active": 2, "waiting": 3}}])
            return _resp("GET", url, 200, [])

    with patch("backend.immich_client.httpx.AsyncClient", FakeAsyncClient):
        up = await client.upload_asset(sample, "2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z", duration_ms=1234.6, profile_id="4k_archival")
        assert up["id"] == "new-v4-id"
        post_data = next(d for m, u, d in captured if m == "POST" and u.endswith("/assets"))
        assert "deviceId" not in post_data
        assert "deviceAssetId" not in post_data
        assert post_data["duration"] == "1235"
        assert json.loads(post_data["metadata"])["immichslim"]["profile"] == "4k_archival"

        # copy_asset_metadata returns False on 404 so caller falls back cleanly
        assert await client.copy_asset_metadata("old", "new") is False

        # update_asset tries PATCH then falls back to PUT on 405
        await client.update_asset("new", {"description": "hi"})
        assert any(m == "PATCH" and u.endswith("/assets/new") for m, u, _ in captured)
        assert any(m == "PUT" and u.endswith("/assets/new") for m, u, _ in captured)

        # get_queued_job_count reads /api/queues list
        assert await client.get_queued_job_count() == 5


def test_exiftool_cve_preflight_warning() -> None:
    with patch("backend.preflight.shutil.which", return_value="/usr/local/bin/exiftool"), patch(
        "backend.preflight.subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout="13.50\n", stderr=""),
    ), patch("backend.media_engine._ffmpeg_capabilities", return_value={
        "ffmpeg": "/usr/bin/ffmpeg",
        "ffprobe": "/usr/bin/ffprobe",
        "sips": None,
        "avifenc": None,
        "has_videotoolbox_hevc": False,
        "has_libx265": True,
        "has_libsvtav1": False,
        "has_zscale": True,
        "has_tonemap": True,
        "is_macos": False,
        "is_apple_silicon": False,
    }):
        res = check_preflight(Path("."))
        et_check = next(c for c in res["checks"] if c["name"] == "exiftool")
        assert et_check["warning"] is True
        assert "13.69" in et_check["detail"]


def test_media_engine_rotation_vfr_slowmo_and_soft_cap(tmp_path: Path) -> None:
    src = tmp_path / "portrait.mov"
    dst = tmp_path / "portrait_h265.mp4"
    src.write_bytes(b"0" * 1000)
    dst.write_bytes(b"0" * 500)

    # Display dimensions swapped for 90-degree rotated portrait video
    probe = MediaProbe(
        path=src,
        size_bytes=20_000_000,
        duration_sec=10.0,
        width=3840,
        height=2160,
        display_width=2160,
        display_height=3840,
        rotation=90,
        fps=60.0,
        codec_name="hevc",
        bitrate_bps=16_000_000,
    )
    opts = VideoConversionOptions(encoder_engine="videotoolbox", max_resolution="1080p", max_fps=30, audio_mode="aac_192")
    with patch("backend.media_engine._ffmpeg_capabilities", return_value={
        "ffmpeg": "ffmpeg",
        "ffprobe": "ffprobe",
        "is_macos": True,
        "is_apple_silicon": True,
        "hevc_videotoolbox": True,
        "has_videotoolbox_hevc": True,
        "has_zscale": True,
        "has_tonemap": True,
        "has_colorspace": True,
    }):
        cmd, enc = build_video_ffmpeg_command(src, dst, probe, opts)
        assert enc == "hevc_videotoolbox"
        assert "scale=1080:-2:flags=lanczos,fps=30" in cmd
        assert "-fps_mode" in cmd and "cfr" in cmd
        assert "aresample=async=1000:first_pts=0" in cmd
        # Soft 85% ceiling from 16Mbps -> 13.6Mbps
        assert "-maxrate" in cmd and "13600000" in cmd

    # Slow-mo guard
    slow_probe = MediaProbe(path=src, width=1920, height=1080, fps=120.0, codec_name="hevc")
    assert "slow-mo" in (should_skip_video_smart(slow_probe, opts) or "").lower()

    # Pre-download bitrate/codec smart skip
    assert "Pre-skipped" in (should_skip_bitrate_pre_download("hevc", 1920, 1080, 5_000_000, 10.0, 30.0, VideoConversionOptions()) or "")

    # ExifTool LargeFileSupport + QuickTimeUTC + clear_video_rotation
    et = ExifToolRunner()
    captured_args: list[list[str]] = []
    et.execute = lambda args: (captured_args.append(args), "1 image files updated")[1]  # type: ignore[method-assign]
    et.copy_metadata(src, dst, clear_video_rotation=True)
    assert "LargeFileSupport=1" in captured_args[0]
    assert "QuickTimeUTC=1" in captured_args[0]
    assert "-Rotation=" in captured_args[0]
    assert "-QuickTime:Rotation=" in captured_args[0]

    # Gain-map photo detection
    et_gm = MagicMock()
    et_gm.read_metadata.return_value = {"MakerNotes:HDRGainMapVersion": 131072}
    assert detect_hdr_gain_map_photo(src, exiftool=et_gm) is True

    # Orientation mismatch rejection in verify_converted_media
    mock_et = MagicMock()
    mock_et.read_metadata.return_value = {}
    op = MediaProbe(path=src, width=1080, height=1920, display_width=1080, display_height=1920, duration_sec=5.0, codec_name="hevc")
    np_flipped = MediaProbe(path=dst, width=1920, height=1080, display_width=1920, display_height=1080, duration_sec=5.0, codec_name="hevc")
    with patch("backend.media_engine.probe_media", return_value=np_flipped):
        ver: VerificationResult = verify_converted_media(src, dst, "video", orig_probe=op, exiftool=mock_et)
        assert ver.ok is False
        assert "orientation mismatch" in ver.reason.lower()


def test_database_v120_migrations_backup_and_interrupted(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)

    # Extended probe cache
    db.upsert_probe_entries("src1", [{
        "rel_path": "a/b.mov",
        "size_bytes": 1234,
        "mtime": 100.0,
        "duration_sec": 2.5,
        "codec": "hevc",
        "width": 1920,
        "height": 1080,
        "fps": 30.0,
        "is_hdr": True,
        "bitrate_bps": 4000000,
        "content_id": "CID-123",
    }])
    cached = db.get_cached_probe("src1")
    assert cached["a/b.mov"]["content_id"] == "CID-123"
    assert cached["a/b.mov"]["is_hdr"] is True

    # Interrupted job recovery
    jid = db.create_job("internal", "MyUser", "immichslim_default", False, total_items=2)
    db.update_job(jid, pending_items_json=json.dumps({"mode": "internal", "items": [{"id": "x"}]}))
    assert db.mark_stale_jobs_interrupted() == 1
    interrupted = db.get_interrupted_jobs()
    assert len(interrupted) == 1 and interrupted[0]["id"] == jid

    # Safe iPhone cutoffs in build_job_report
    db.record_asset({
        "job_id": jid,
        "mode": "internal",
        "action_type": "photo_convert",
        "user_or_share": "Alice",
        "profile_id": "immichslim_default",
        "original_meta": {"creation_date": "2023-05-14T10:00:00+00:00"},
        "status": "success",
    })
    rep = db.build_job_report(jid)
    assert rep["safe_iphone_cutoffs"] == [{"user": "Alice", "cutoff_date": "2023-05-14"}]

    # VACUUM INTO hot backup
    bak = db.create_vacuum_backup(tmp_path / "snap.db")
    assert bak.exists() and bak.stat().st_size > 0
    conn = sqlite3.connect(bak)
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    conn.close()
    db.close()


def test_temp_disk_guard_memory_pressure_and_rate_limiter(tmp_path: Path) -> None:
    tm = TempManager(tmp_path / ".temp")
    ok, free_b, req_b = tm.has_sufficient_disk_space(orig_size_bytes=1024, min_free_gb=0.0001)
    assert ok is True and free_b > 0 and req_b > 0

    pg = PowerGuard()
    assert pg.get_memory_pressure() in ("normal", "warn", "critical")

    limiter = LoginRateLimiter(max_attempts=3)
    for _ in range(3):
        limiter.record_failure("127.0.0.1", "alice")
    allowed, wait_sec = limiter.check_allowed("127.0.0.1", "alice")
    assert allowed is False and wait_sec >= 1
    limiter.record_success("127.0.0.1", "alice")
    assert limiter.check_allowed("127.0.0.1", "alice")[0] is True


@pytest.mark.asyncio
async def test_immich_ml_duplicates_mode(tmp_path: Path) -> None:
    cfg = RootConfig()
    from backend.config import ImmichInstanceConfig, ImmichUserConfig

    cfg.immich_instances = [
        ImmichInstanceConfig(
            id="inst1",
            name="Home",
            server_url="http://immich.local",
            users=[ImmichUserConfig(id="u1", name="Alice", api_key="k1", enabled=True)],
        )
    ]
    ml_payload = [
        {
            "duplicateId": "dup-grp-1",
            "assets": [
                {"id": "a1", "originalFileName": "IMG_1.HEIC", "type": "IMAGE", "exifInfo": {"fileSizeInByte": 4000, "exifImageWidth": 4032, "exifImageHeight": 3024}},
                {"id": "a2", "originalFileName": "IMG_1.JPG", "type": "IMAGE", "exifInfo": {"fileSizeInByte": 2000, "exifImageWidth": 2000, "exifImageHeight": 1500}},
            ],
        }
    ]
    with patch("backend.duplicates.ImmichClient.list_ml_duplicates", new=AsyncMock(return_value=ml_payload)):
        res = await scan_duplicates(cfg, None, tmp_path, source_keys=None, match_mode="immich_ml")
        assert res["group_count"] == 1
        assert res["groups"][0]["match_type"] == "immich_ml"
        assert res["groups"][0]["reclaimable_bytes"] == 2000
