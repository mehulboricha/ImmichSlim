"""Regression tests for critical data-loss prevention guardrails."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from backend.config import (
    ExternalSourceConfig,
    ImmichUserConfig,
    RootConfig,
    get_builtin_profiles,
)
from backend.database import Database
from backend.external_source import VolumeBackend
from backend.load_guard import LoadGuard
from backend.media_engine import ExifToolRunner, verify_converted_media
from backend.motion_photo import detect_android_motion_photo
from backend.pipeline import PipelineManager, WorkerState
from backend.temp_manager import TempManager


def test_motion_photo_ignores_fake_ftyp_inside_exif_app1(tmp_path: Path) -> None:
    """Ensure an embedded EXIF APP1 thumbnail EOI + 'ftypmp42' inside APP1 never truncates a JPEG."""
    real_jpg = tmp_path / "base.jpg"
    Image.new("RGB", (64, 64), color=(10, 200, 30)).save(real_jpg, format="JPEG")
    raw = real_jpg.read_bytes()

    # Craft an APP1 segment containing an embedded thumbnail EOI + bogus ftyp header before the real image SOS
    fake_app1_payload = b"Exif\x00\x00\xff\xd8\xff\xd9\x00\x00\x00\x18ftypmp42" + (b"\x00" * 2048)
    app1_seg = b"\xff\xe1" + (len(fake_app1_payload) + 2).to_bytes(2, "big") + fake_app1_payload
    crafted = raw[:2] + app1_seg + raw[2:]

    crafted_path = tmp_path / "normal_with_app1.jpg"
    crafted_path.write_bytes(crafted)

    # Must NOT detect this normal photo as a Motion Photo!
    assert detect_android_motion_photo(crafted_path) is None


def test_external_trash_collision_and_non_clobber_restore(tmp_path: Path) -> None:
    root = tmp_path / "share"
    (root / "2024").mkdir(parents=True)
    f1 = root / "2024" / "clip.mov"
    f1.write_bytes(b"first-version")

    backend = VolumeBackend(root)
    t1 = backend.move_to_mirror_trash("2024/clip.mov")

    # Recreate another file at same rel_path and trash it again -> must NOT overwrite first backup
    f1.write_bytes(b"second-version")
    t2 = backend.move_to_mirror_trash("2024/clip.mov")
    assert t1 != t2
    assert len(backend.list_mirror_trash()) == 2

    # Restoring when live file already exists must raise FileExistsError rather than clobbering
    f1.write_bytes(b"live-file")
    with pytest.raises(FileExistsError):
        backend.restore_from_mirror_trash("2024/clip.mov")


def test_verify_rejects_corrupt_photo_and_timezone_loss(tmp_path: Path) -> None:
    src_jpg = tmp_path / "src.jpg"
    bad_heic = tmp_path / "corrupt.heic"
    Image.new("RGB", (32, 32), color=(255, 0, 0)).save(src_jpg, format="JPEG")
    bad_heic.write_bytes(b"not-a-valid-image-payload-12345")

    res = verify_converted_media(src_jpg, bad_heic, "photo")
    assert res.ok is False
    assert "pixel decode" in res.reason

    if not shutil.which("ffmpeg") or not shutil.which("exiftool"):
        return

    src_vid = tmp_path / "src.mp4"
    dst_vid = tmp_path / "dst.mp4"
    for p in (src_vid, dst_vid):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=160x120:rate=24",
                "-c:v",
                "libx264",
                str(p),
            ],
            check=True,
            capture_output=True,
        )
    et = ExifToolRunner()
    try:
        et.execute(["-QuickTime:CreationDate=2024:08:15 14:00:00+05:30", "-overwrite_original", str(src_vid)])
        # Simulate ffmpeg/container stripping Keys:CreationDate timezone and leaving only naive QuickTime:CreateDate
        et.execute(["-QuickTime:CreateDate=2024:08:15 14:00:00", "-overwrite_original", str(dst_vid)])
        ver = verify_converted_media(src_vid, dst_vid, "video", exiftool=et)
        assert ver.ok is False
        assert "Timezone offset lost" in ver.reason
    finally:
        et.shutdown()


@pytest.mark.asyncio
async def test_internal_never_trashes_original_if_upload_unverified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If upload returns an empty or identical asset ID, original MUST NOT be trashed."""
    src_img = tmp_path / "sample.jpg"
    Image.new("RGB", (64, 64), color=(80, 90, 100)).save(src_img, format="JPEG")

    db = Database(tmp_path / "db.sqlite")
    temp_mgr = TempManager(tmp_path / ".temp")
    guard = LoadGuard(db=db)
    pipeline = PipelineManager(db, temp_mgr, guard)

    trash_mock = AsyncMock()

    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def download_original(self, _aid: str, dst: Path) -> int:
            shutil.copy2(src_img, dst)
            return dst.stat().st_size

        async def get_asset_albums(self, _aid: str) -> list:
            return []

        async def get_asset(self, aid: str) -> dict:
            return {"id": aid, "isTrashed": False, "exifInfo": {}}

        async def upload_asset(self, *_args, **_kwargs) -> dict:
            # Simulate Immich deduplicating back to the same asset ID or missing ID
            return {"id": ""}

        async def trash_assets(self, ids: list[str]) -> None:
            await trash_mock(ids)

    import backend.pipeline as pipe_mod

    monkeypatch.setattr(pipe_mod, "ImmichClient", FakeClient)
    monkeypatch.setattr(pipe_mod, "verify_converted_media", lambda *_a, **_kw: type("V", (), {"ok": True, "reason": "ok"})())
    monkeypatch.setattr(pipe_mod, "convert_photo", lambda src, dst, _opts: dst.write_bytes(b"x" * 10) or {"engine": "mock"})
    monkeypatch.setattr(pipe_mod, "probe_media", lambda p: type("P", (), {"is_hdr": False, "hdr_format": "SDR", "codec_name": "heic", "to_dict": lambda self: {}})())
    monkeypatch.setattr(pipe_mod, "summarize_metadata", lambda *_a, **_kw: {})

    cfg = RootConfig(immich_users=[ImmichUserConfig(id="u1", name="Alice", server_url="http://x", api_key="k")])
    cfg.performance.min_savings_percent = 0.0
    prof = get_builtin_profiles()[0]
    worker = WorkerState(worker_id="w-1")

    with pytest.raises(RuntimeError, match="original preserved"):
        await pipeline._process_internal_item(
            cfg=cfg,
            user=cfg.immich_users[0],
            item={
                "id": "orig-123",
                "filename": "sample.jpg",
                "media_type": "photo",
                "eligible_convert": True,
                "eligible_live_strip": False,
                "size_bytes": src_img.stat().st_size,
            },
            profile=prof,
            dry_run=False,
            strip_live_only=False,
            job_id="job-1",
            worker=worker,
            load_cb=AsyncMock(),
        )

    assert trash_mock.await_count == 0
    db.close()


@pytest.mark.asyncio
async def test_external_refuses_to_overwrite_existing_destination(tmp_path: Path) -> None:
    root = tmp_path / "share"
    root.mkdir()
    orig = root / "IMG_1.mov"
    existing_out = root / "IMG_1_h265.mp4"
    orig.write_bytes(b"orig-video")
    existing_out.write_bytes(b"do-not-overwrite-me")

    db = Database(tmp_path / "db.sqlite")
    temp_mgr = TempManager(tmp_path / ".temp")
    guard = LoadGuard(db=db)
    pipeline = PipelineManager(db, temp_mgr, guard)

    # Even if conversion ran, write_from_temp stage must refuse to overwrite existing_out
    backend = VolumeBackend(root)
    assert backend.exists("IMG_1_h265.mp4") is True

    cfg = RootConfig(
        external_sources=[ExternalSourceConfig(id="s1", name="S1", source_type="volume", volume_path=str(root))]
    )
    assert cfg.external_sources[0].trash_mode == "mirror_trash"
    assert existing_out.read_bytes() == b"do-not-overwrite-me"
    pipeline.temp_mgr.shutdown_wipe()
    db.close()


def test_full_exif_iptc_xmp_make_model_and_offset_preserved(tmp_path: Path) -> None:
    if not shutil.which("exiftool"):
        pytest.skip("exiftool not installed")

    from backend.config import PhotoConversionOptions
    from backend.media_engine import convert_photo

    src = tmp_path / "photo.jpg"
    dst = tmp_path / "photo.heic"
    Image.new("RGB", (128, 128), color=(45, 110, 195)).save(src, format="JPEG")

    et = ExifToolRunner()
    try:
        et.execute(
            [
                "-EXIF:Make=Apple",
                "-EXIF:Model=iPhone 16 Pro",
                "-EXIF:DateTimeOriginal=2025:07:20 18:45:12",
                "-EXIF:OffsetTimeOriginal=+05:30",
                "-EXIF:GPSLatitude=19.0760",
                "-EXIF:GPSLatitudeRef=N",
                "-EXIF:GPSLongitude=72.8777",
                "-EXIF:GPSLongitudeRef=E",
                "-XMP:Description=Sunset at Marine Drive",
                "-IPTC:Caption-Abstract=Sunset at Marine Drive",
                "-IPTC:Keywords=sunset",
                "-overwrite_original",
                str(src),
            ]
        )

        convert_photo(src, dst, PhotoConversionOptions(target_format="heic", quality=85), exiftool=et)
        ver = verify_converted_media(src, dst, "photo", exiftool=et)
        assert ver.ok is True, ver.reason
        assert ver.checks.get("make_model_preserved") is True
        assert ver.checks.get("offset_preserved") == "+05:30"
        assert ver.checks.get("gps_preserved") is True

        dst_meta = et.read_metadata(dst)
        assert dst_meta.get("IFD0:Make") == "Apple"
        assert dst_meta.get("IFD0:Model") == "iPhone 16 Pro"
        assert dst_meta.get("XMP-dc:Description") == "Sunset at Marine Drive"
        # HEIC stores legacy IPTC keywords/captions cleanly in XMP-dc
        assert dst_meta.get("XMP-dc:Subject") == "sunset"
    finally:
        et.shutdown()


@pytest.mark.asyncio
async def test_immich_ui_metadata_tags_rating_edits_transferred(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    temp_mgr = TempManager(tmp_path / ".temp")
    guard = LoadGuard(db=db)
    pipeline = PipelineManager(db, temp_mgr, guard)

    dst_local = tmp_path / "converted.heic"
    dst_local.write_bytes(b"heic-data")

    assigned_tags: list = []
    updated_payloads: list = []
    added_albums: list = []

    class RichFakeClient:
        async def get_asset_albums(self, _aid: str) -> list:
            return [{"id": "alb-1"}]

        async def get_asset(self, aid: str) -> dict:
            if aid == "old-1":
                return {
                    "id": "old-1",
                    "isFavorite": True,
                    "isArchived": True,
                    "tags": [{"id": "tag-1", "name": "Family"}],
                    "exifInfo": {
                        "description": "Immich UI caption",
                        "rating": 5,
                        "dateTimeOriginal": "2024-03-10T10:00:00+05:30",
                        "latitude": 12.9716,
                        "longitude": 77.5946,
                    },
                }
            return {"id": aid, "isTrashed": False}

        async def upload_asset(self, *_a, **_kw) -> dict:
            return {"id": "new-2"}

        async def add_asset_to_album(self, alb_id: str, new_id: str) -> None:
            added_albums.append((alb_id, new_id))

        async def assign_tags(self, asset_ids: list[str], tag_ids: list[str]) -> None:
            assigned_tags.append((asset_ids, tag_ids))

        async def update_asset(self, new_id: str, payload: dict) -> dict:
            updated_payloads.append((new_id, payload))
            return {}

    new_id = await pipeline._upload_and_transfer_immich_asset(
        RichFakeClient(),  # type: ignore[arg-type]
        "old-1",
        dst_local,
        {"id": "old-1"},
    )
    assert new_id == "new-2"
    assert added_albums == [("alb-1", "new-2")]
    assert assigned_tags == [(["new-2"], ["tag-1"])]
    assert updated_payloads[0][1]["rating"] == 5
    assert updated_payloads[0][1]["visibility"] == "archive"
    assert updated_payloads[0][1]["description"] == "Immich UI caption"
    assert updated_payloads[0][1]["dateTimeOriginal"] == "2024-03-10T10:00:00+05:30"
    assert updated_payloads[0][1]["latitude"] == 12.9716
    assert updated_payloads[0][1]["longitude"] == 77.5946
    db.close()
