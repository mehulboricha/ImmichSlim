"""Unit tests for ImmichSlim v1.1.0 features."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image

from backend.config import (
    ExternalSourceConfig,
    ImmichInstanceConfig,
    ImmichUserConfig,
    LoadGuardConfig,
    RootConfig,
    VideoConversionOptions,
    get_builtin_profiles,
    resolve_admin_immich_credentials,
    resolve_conversion_age_days,
    video_already_has_target_suffix,
)
from backend.database import Database
from backend.external_source import VolumeBackend
from backend.load_guard import LoadGuard, LoadReading
from backend.media_engine import (
    MediaProbe,
    evaluate_profile_skip_reason,
    generate_visual_comparison,
    should_skip_video_smart,
)
from backend.motion_photo import detect_android_motion_photo, strip_android_motion_photo
from backend.pipeline import PipelineManager
from backend.temp_manager import TempManager


def test_h265_suffix_always_skipped_across_profiles() -> None:
    profiles = {p.id: p for p in get_builtin_profiles()}
    av1_prof = profiles["max_space_saver"]

    # Even under AV1 profile, an existing _h265 video MUST be skipped
    assert video_already_has_target_suffix("2022_trip_h265.mp4", av1_prof.video) is True
    assert video_already_has_target_suffix("2022_trip_H265.MOV", av1_prof.video) is True
    assert evaluate_profile_skip_reason("2022_trip_h265.mp4", "video", av1_prof) is not None
    assert evaluate_profile_skip_reason("2022_trip.mov", "video", av1_prof) is None


def test_smart_video_pre_skip() -> None:
    # Smart Pre-Skip is enabled by default across profiles
    default_prof = get_builtin_profiles()[0]
    assert default_prof.video.skip_if_already_target_codec is True

    opts = VideoConversionOptions(
        target_codec="h265",
        max_resolution="1080p",
        skip_if_max_bitrate_mbps=10.0,
    )
    assert opts.skip_if_already_target_codec is True
    compact_1080 = MediaProbe(
        path=Path("a.mp4"),
        size_bytes=5_000_000,
        duration_sec=10.0,
        width=1920,
        height=1080,
        codec_name="hevc",
    )
    assert should_skip_video_smart(compact_1080, opts) is not None

    # 4K HEVC should NOT be skipped when target is 1080p
    uhd_hevc = MediaProbe(
        path=Path("b.mp4"),
        size_bytes=20_000_000,
        duration_sec=10.0,
        width=3840,
        height=2160,
        codec_name="hevc",
    )
    assert should_skip_video_smart(uhd_hevc, opts) is None


def test_android_motion_photo_detect_and_strip(tmp_path: Path) -> None:
    src = tmp_path / "PXL_20250101_001.MP.jpg"
    dst = tmp_path / "stripped.jpg"
    raw_jpg = tmp_path / "base.jpg"

    Image.new("RGB", (64, 64), color=(120, 180, 220)).save(raw_jpg, format="JPEG")
    jpg_bytes = raw_jpg.read_bytes()
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + (b"\xaa" * 4096)
    src.write_bytes(jpg_bytes + fake_mp4)

    info = detect_android_motion_photo(src)
    assert info is not None
    assert info["is_motion_photo"] is True
    assert info["embedded_video_bytes"] == len(fake_mp4)

    res = strip_android_motion_photo(src, dst)
    assert res["still_bytes"] > 0
    assert res["stripped_video_bytes"] >= 4096
    assert detect_android_motion_photo(dst) is None
    with Image.open(dst) as im:
        assert im.size == (64, 64)


def test_external_mirror_trash_restore_and_purge(tmp_path: Path) -> None:
    root = tmp_path / "media"
    (root / "2024").mkdir(parents=True)
    (root / "2024" / "a.mov").write_bytes(b"video-a")
    (root / "2024" / "b.mov").write_bytes(b"video-b")

    backend = VolumeBackend(root)
    backend.move_to_mirror_trash("2024/a.mov")
    backend.move_to_mirror_trash("2024/b.mov")
    assert not (root / "2024" / "a.mov").exists()

    trash = backend.list_mirror_trash()
    assert len(trash) == 2

    backend.restore_from_mirror_trash("2024/a.mov")
    assert (root / "2024" / "a.mov").exists()
    assert len(backend.list_mirror_trash()) == 1

    purged = backend.purge_mirror_trash(older_than_days=None)
    assert purged["deleted_files"] == 1
    assert len(backend.list_mirror_trash()) == 0


@pytest.mark.asyncio
async def test_undo_external_job_and_dry_run_report(tmp_path: Path) -> None:
    root = tmp_path / "share"
    (root / "2024").mkdir(parents=True)
    orig = root / "2024" / "clip.mov"
    conv = root / "2024" / "clip_h265.mp4"
    orig.write_bytes(b"original-video-bytes")
    conv.write_bytes(b"smaller")

    backend = VolumeBackend(root)
    backend.move_to_mirror_trash("2024/clip.mov")

    db = Database(tmp_path / "test.db")
    temp_mgr = TempManager(tmp_path / ".temp")
    guard = LoadGuard(db=db)
    pipeline = PipelineManager(db, temp_mgr, guard)

    job_id = db.create_job("external", "Share1", "immichslim_default", dry_run=False, total_items=1)
    db.record_asset(
        {
            "job_id": job_id,
            "mode": "external",
            "action_type": "video_convert",
            "user_or_share": "Share1",
            "profile_id": "immichslim_default",
            "original_path": "2024/clip.mov",
            "new_path": "2024/clip_h265.mp4",
            "original_size": 20,
            "new_size": 7,
            "bytes_saved": 13,
            "hdr_flag": True,
            "status": "success",
            "dry_run": False,
        }
    )
    db.update_job(job_id, status="completed", succeeded_items=1, bytes_saved=13)

    report = db.build_job_report(job_id)
    assert report["hdr_videos"] == 1
    assert report["estimated_saved_bytes"] == 13

    cfg = RootConfig(
        external_sources=[
            ExternalSourceConfig(id="s1", name="Share1", source_type="volume", volume_path=str(root))
        ]
    )
    undo_res = await pipeline.undo_job(cfg, job_id)
    assert undo_res["restored_count"] == 1
    assert orig.exists()
    assert not conv.exists()
    assert db.is_already_processed("external", original_path="2024/clip.mov", action_type="video_convert") is False
    db.close()


def test_visual_comparison_ssim_psnr(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    src = tmp_path / "orig.png"
    dst = tmp_path / "conv.jpg"
    work = tmp_path / "work"
    work.mkdir()

    Image.new("RGB", (128, 128), color=(40, 120, 200)).save(src, format="PNG")
    Image.new("RGB", (128, 128), color=(41, 120, 199)).save(dst, format="JPEG", quality=90)

    res = generate_visual_comparison(src, dst, "photo", work)
    assert res["before_data_url"].startswith("data:image/png;base64,")
    assert res["after_data_url"].startswith("data:image/png;base64,")
    assert res["ssim"] is not None and res["ssim"] > 0.95
    assert res["psnr_db"] is not None and res["psnr_db"] > 30.0


@pytest.mark.asyncio
async def test_load_guard_checks_immich_job_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    guard = LoadGuard()

    async def fake_probe(_cfg: LoadGuardConfig) -> LoadReading:
        return LoadReading(load_1m=2.0, status="green", paused=False)

    q_counts = iter([80, 10])

    async def fake_queue() -> int:
        return next(q_counts)

    async def fast_sleep(_sec: float) -> None:
        return None

    guard.probe = fake_probe  # type: ignore[method-assign]
    monkeypatch.setattr(asyncio, "sleep", fast_sleep)

    events: list[bool] = []

    async def on_change(paused: bool, _r: LoadReading) -> None:
        events.append(paused)

    cfg = LoadGuardConfig(
        enabled=True,
        max_load_threshold=8.0,
        poll_interval_sec=2,
        check_immich_jobs=True,
        max_immich_queued_jobs=50,
    )
    await guard.wait_if_overloaded(cfg, on_state_change=on_change, immich_queue_fn=fake_queue)
    assert events == [True, False]


def test_resolve_admin_immich_credentials_priority() -> None:
    std_user = ImmichUserConfig(id="u1", name="Bob", user_type="standard", api_key="k1", is_admin=False)
    adm_user = ImmichUserConfig(id="u2", name="Alice", user_type="admin", api_key="k2", is_admin=True)

    inst_std_only = ImmichInstanceConfig(
        id="inst-a",
        name="Instance A",
        server_url="http://immich-a:2283",
        users=[std_user],
    )
    inst_with_admin = ImmichInstanceConfig(
        id="inst-b",
        name="Instance B",
        server_url="http://immich-b:2283",
        users=[std_user.model_copy(update={"id": "u3"}), adm_user],
    )
    cfg = RootConfig(immich_instances=[inst_std_only, inst_with_admin])

    # Instance-scoped resolution strictly stays within the target instance
    assert resolve_admin_immich_credentials(cfg, instance=inst_std_only) is None
    assert resolve_admin_immich_credentials(cfg, instance=inst_with_admin) == (
        "http://immich-b:2283",
        "k2",
        "Instance B · Alice (Admin)",
    )

    # External source linked to Instance B inherits Instance B's admin user automatically
    ext = ExternalSourceConfig(id="e1", name="NAS", immich_instance_id="inst-b")
    assert resolve_admin_immich_credentials(cfg, external_source=ext) == (
        "http://immich-b:2283",
        "k2",
        "Instance B · Alice (Admin)",
    )


def test_per_instance_profile_resolution() -> None:
    custom_override = get_builtin_profiles()[1].model_copy(deep=True)
    custom_override.id = "inst1_custom"
    inst1 = ImmichInstanceConfig(
        id="inst-1",
        name="Pi",
        server_url="http://pi:2283",
        active_profile_id="max_space_saver",
        profile_override=custom_override,
        users=[ImmichUserConfig(id="u1", name="U1", user_type="standard", api_key="k")],
    )
    inst2 = ImmichInstanceConfig(
        id="inst-2",
        name="NAS",
        server_url="http://nas:2283",
        active_profile_id="4k_archival",
        users=[ImmichUserConfig(id="u2", name="U2", user_type="admin", api_key="k")],
    )
    ext2 = ExternalSourceConfig(id="ext-2", name="NAS Share", immich_instance_id="inst-2")
    ext_standalone = ExternalSourceConfig(
        id="ext-solo",
        name="Standalone USB",
        immich_instance_id="",
        active_profile_id="universal_compatibility",
        load_guard=LoadGuardConfig(enabled=True, max_load_threshold=4.5),
    )
    cfg = RootConfig(immich_instances=[inst1, inst2], external_sources=[ext2, ext_standalone])

    fallback = cfg.get_profile("immichslim_default")
    assert cfg.resolve_item_profile("internal", {"user_id": "u1"}, fallback, use_instance_profiles=True).id == "inst1_custom"
    assert cfg.resolve_item_profile("internal", {"user_id": "u2"}, fallback, use_instance_profiles=True).id == "4k_archival"
    assert cfg.resolve_item_profile("external", {"source_id": "ext-2"}, fallback, use_instance_profiles=True).id == "4k_archival"
    assert cfg.resolve_item_profile("external", {"source_id": "ext-solo"}, fallback, use_instance_profiles=True).id == "universal_compatibility"
    assert cfg.resolve_item_profile("internal", {"user_id": "u1"}, fallback, use_instance_profiles=False).id == "immichslim_default"

    assert resolve_conversion_age_days(365, fallback) == 365
    custom_age_prof = fallback.model_copy(update={"conversion_age_days": 180})
    assert resolve_conversion_age_days(365, custom_age_prof) == 180
    assert resolve_conversion_age_days(365, custom_age_prof, override_days=90) == 90


def test_smb_share_enum_ndr_parser_and_volume_browser(tmp_path: Path) -> None:
    import struct

    from backend.external_source import (
        _ndr_encode_wstring,
        _parse_netr_share_enum_stub,
        browse_volume_directory,
    )

    # Build valid MS-SRVS NetrShareEnum Level 1 stub containing Photos (Disk), ADMIN$ (Special Disk), IPC$ (IPC)
    stub = bytearray()
    stub += struct.pack("<IIIIII", 1, 1, 0x00020000, 3, 0x00020004, 3)
    # 3 SHARE_INFO_1 entries: (netname_ptr, type, remark_ptr)
    stub += struct.pack("<III", 0x00020008, 0x00000000, 0x0002000C)  # Photos
    stub += struct.pack("<III", 0x00020010, 0x80000000, 0)           # ADMIN$
    stub += struct.pack("<III", 0x00020014, 0x80000003, 0)           # IPC$
    # Deferred strings in exact order of non-zero pointers
    stub += _ndr_encode_wstring("Photos")
    stub += _ndr_encode_wstring("Family Share")
    stub += _ndr_encode_wstring("ADMIN$")
    stub += _ndr_encode_wstring("IPC$")

    shares = _parse_netr_share_enum_stub(bytes(stub))
    assert shares == [{"name": "Photos", "remark": "Family Share", "hidden": False}]

    # Level 0 stub containing Photos and IPC$
    stub0 = bytearray()
    stub0 += struct.pack("<IIIIII", 0, 0, 0x00020000, 2, 0x00020004, 2)
    stub0 += struct.pack("<II", 0x00020008, 0x0002000C)
    stub0 += _ndr_encode_wstring("Photos")
    stub0 += _ndr_encode_wstring("IPC$")
    shares0 = _parse_netr_share_enum_stub(bytes(stub0), level=0)
    assert shares0 == [{"name": "Photos", "remark": "", "hidden": False}]

    from backend.config import ExternalSourceConfig
    from backend.external_source import SmbBackend

    try:
        SmbBackend(
            ExternalSourceConfig(name="TestNAS", source_type="smb", smb_host="192.168.1.50", smb_share="")
        ).test_connection()
        raise AssertionError("Expected ValueError for empty smb_share")
    except ValueError as exc:
        assert "SMB share name is required" in str(exc)

    from unittest.mock import MagicMock, patch

    from backend.external_source import browse_smb_directory

    fake_dir = MagicMock()
    fake_dir.name = "2024"
    fake_dir.is_dir.return_value = True
    fake_file = MagicMock()
    fake_file.name = "IMG_001.jpg"
    fake_file.is_dir.return_value = False
    with patch.object(SmbBackend, "_scandir_compat", return_value=[fake_dir, fake_file]):
        smb_res = browse_smb_directory(host="192.168.1.50", share="Photos", rel_path="Trips")
    assert smb_res["kind"] == "folders"
    assert smb_res["entries"] == [{"name": "2024", "rel_path": "Trips/2024"}]

    smb_backend = SmbBackend(
        ExternalSourceConfig(
            name="PiNAS",
            source_type="smb",
            smb_host="smb://192.168.1.51",
            smb_share="Seagate",
            smb_base_path="Backups/OneDrive/Pictures",
        )
    )
    assert smb_backend._unc() == "\\\\192.168.1.51\\Seagate\\Backups\\OneDrive\\Pictures"
    assert smb_backend._unc("2024/IMG_1.heic") == "\\\\192.168.1.51\\Seagate\\Backups\\OneDrive\\Pictures\\2024\\IMG_1.heic"

    sub_a = tmp_path / "Photos"
    sub_a.mkdir()
    (tmp_path / ".hidden").mkdir()
    res = browse_volume_directory(str(tmp_path))
    assert res["path"] == str(tmp_path.resolve())
    assert [e["name"] for e in res["entries"]] == ["Photos"]


@pytest.mark.asyncio
async def test_live_policy_keep_enforcement_and_background_scan_manager(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from unittest.mock import AsyncMock, patch

    from backend.config import (
        ConversionProfile,
        ExternalSourceConfig,
        ImmichInstanceConfig,
        ImmichUserConfig,
        LivePhotoOptions,
        RootConfig,
    )
    from backend.database import Database
    from backend.external_source import VolumeBackend, scan_external_candidates
    from backend.immich_client import classify_internal_candidates
    from backend.scan_manager import ScanManager

    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    old_400d = (now - timedelta(days=400)).isoformat()
    recent_20d = (now - timedelta(days=20)).isoformat()

    # 1. Internal: policy='keep' must protect Live Photo even if old enough
    keep_prof = ConversionProfile(id="keep_p", name="Keep", live_photo=LivePhotoOptions(policy="keep"))
    u = ImmichUserConfig(id="u1", name="Alice", server_url="http://immich.local:2283", api_key="k1")
    live_assets = [
        {
            "id": "still-keep",
            "type": "IMAGE",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "IMG_1.JPG",
            "localDateTime": old_400d,
            "livePhotoVideoId": "mov-keep",
            "exifInfo": {"fileSizeInByte": 2_000_000},
        },
        {
            "id": "mov-keep",
            "type": "VIDEO",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "IMG_1.MOV",
            "localDateTime": old_400d,
            "exifInfo": {"fileSizeInByte": 3_000_000},
        },
    ]
    assert classify_internal_candidates(live_assets, u, 365, keep_prof, now=now) == []

    # 2. External: policy='keep' skips verified Live Photo .mov
    ext_dir = tmp_path / "ext_keep"
    ext_dir.mkdir()
    (ext_dir / "IMG_2.HEIC").write_bytes(b"heic")
    (ext_dir / "IMG_2.MOV").write_bytes(b"mov")
    ext_cfg = ExternalSourceConfig(name="Vol", source_type="volume", volume_path=str(ext_dir))
    with patch("backend.external_source.probe_video_duration", return_value=2.5):
        cands_keep = scan_external_candidates(
            ext_cfg, 365, keep_prof, tmp_path / "t", now_ts=(now - timedelta(days=0)).timestamp()
        )
    assert cands_keep == []

    # 3. Background ScanManager enforces per-instance conversion_age_days and profile_override
    prof_custom = ConversionProfile(
        id="inst1_custom",
        name="Inst1 Custom",
        conversion_age_days=10,
        live_photo=LivePhotoOptions(policy="keep"),
    )
    inst1 = ImmichInstanceConfig(
        id="inst1",
        name="FastInst",
        server_url="http://127.0.0.1:2283",
        profile_override=prof_custom,
        users=[ImmichUserConfig(id="u1", name="Alice", api_key="k1")],
    )
    cfg = RootConfig(immich_instances=[inst1])
    emitted: list[dict] = []

    async def _emit(msg: dict) -> None:
        emitted.append(msg)

    mgr = ScanManager(emit_cb=_emit)
    mock_assets = [
        {
            "id": "a20",
            "type": "IMAGE",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "P20.JPG",
            "localDateTime": recent_20d,
            "exifInfo": {"fileSizeInByte": 1_500_000},
        }
    ]
    with patch("backend.scan_manager.ImmichClient.search_internal_assets", new=AsyncMock(return_value=mock_assets)):
        started, _ = await mgr.start_internal(cfg, instance_id="inst1")
        assert started is True
        task = mgr._tasks["internal"]
        await task
    st = mgr.get_all_states()["internal"]
    assert st["status"] == "completed"
    assert st["count"] == 1
    assert st["candidates"][0]["id"] == "a20"
    assert emitted

    # 4. DB is_already_processed isolates identical relative paths across shares
    db = Database(tmp_path / "test.db")
    j_id = db.create_job("external", "ShareA", "immichslim_default", False, 1)
    db.record_asset(
        {
            "job_id": j_id,
            "mode": "external",
            "action_type": "photo_convert",
            "user_or_share": "ShareA",
            "original_path": "2024/IMG_001.JPG",
            "status": "success",
            "dry_run": False,
        }
    )
    assert db.is_already_processed("external", original_path="2024/IMG_001.JPG", action_type="photo_convert", user_or_share="ShareA") is True
    assert db.is_already_processed("external", original_path="2024/IMG_001.JPG", action_type="photo_convert", user_or_share="ShareB") is False
    db.close()

    # 5. VolumeBackend.delete_from_mirror_trash removes trashed file only
    live_file = ext_dir / "IMG_2.HEIC"
    trash_file = ext_dir / "_ImmichSlim_Trash" / "old.jpg"
    trash_file.parent.mkdir(parents=True)
    trash_file.write_bytes(b"old")
    vb = VolumeBackend(ext_dir)
    vb.delete_from_mirror_trash("old.jpg")
    assert not trash_file.exists()
    assert live_file.exists()

    # 6. Default min_savings_percent is 0.0 (keep any smaller file) and build_job_report includes items/reasons
    from backend.config import PerformanceConfig

    assert PerformanceConfig().min_savings_percent == 0.0
    db2 = Database(tmp_path / "report.db")
    jid = db2.create_job("internal", "UserA", "immichslim_default", False, 2)
    db2.record_asset(
        {
            "job_id": jid,
            "mode": "internal",
            "action_type": "photo_convert",
            "user_or_share": "UserA",
            "original_id": "id1",
            "original_path": "larger.jpg",
            "original_size": 1000,
            "new_size": 1068,
            "bytes_saved": 0,
            "status": "skipped",
            "dry_run": False,
            "error_log": "Skipped (converted file is 6.8% larger than original — kept original)",
        }
    )
    rep = db2.build_job_report(jid)
    assert len(rep["items"]) == 1
    assert rep["items"][0]["status"] == "skipped"
    assert "6.8% larger" in rep["items"][0]["reason"]
    db2.close()


def test_skip_tracking_remembers_same_settings_and_resets_on_change(tmp_path: Path) -> None:
    from backend.config import compute_action_settings_signature
    from backend.database import Database
    from backend.scan_manager import ScanManager, ScanState

    prof = get_builtin_profiles()[0].model_copy(deep=True)
    sig_heic85 = compute_action_settings_signature("photo_convert", prof, 0.0)
    prof_heic70 = prof.model_copy(deep=True)
    prof_heic70.photo.quality = 70
    sig_heic70 = compute_action_settings_signature("photo_convert", prof_heic70, 0.0)
    assert sig_heic85 != sig_heic70

    db = Database(tmp_path / "skip_track.db")
    jid = db.create_job("internal", "UserA", prof.id, False, 3)

    # Record a skipped item under HEIC Q85 + a legacy minimal-savings skip (empty sig) + a converted item
    db.record_asset(
        {
            "job_id": jid,
            "mode": "internal",
            "action_type": "photo_convert",
            "user_or_share": "UserA",
            "profile_id": prof.id,
            "settings_sig": sig_heic85,
            "original_id": "asset-larger",
            "original_path": "larger.jpg",
            "status": "skipped",
            "dry_run": False,
            "error_log": "Skipped (converted file is 6.8% larger than original — kept original)",
        }
    )
    db.record_asset(
        {
            "job_id": jid,
            "mode": "internal",
            "action_type": "photo_convert",
            "user_or_share": "UserA",
            "profile_id": prof.id,
            "settings_sig": "",
            "original_id": "asset-legacy-min",
            "original_path": "legacy_min.jpg",
            "status": "skipped",
            "dry_run": False,
            "error_log": "Skipped (minimal savings: 4.0% < 10.0%)",
        }
    )
    db.record_asset(
        {
            "job_id": jid,
            "mode": "internal",
            "action_type": "photo_convert",
            "user_or_share": "UserA",
            "profile_id": prof.id,
            "settings_sig": sig_heic85,
            "original_id": "asset-done",
            "original_path": "done.jpg",
            "status": "success",
            "dry_run": False,
        }
    )

    # Same settings -> asset-larger is remembered as skipped; asset-legacy-min is re-checked under 0% rule
    prior = db.get_prior_resolution(
        "internal",
        original_id="asset-larger",
        action_type="photo_convert",
        profile_id=prof.id,
        settings_sig=sig_heic85,
        min_savings_percent=0.0,
    )
    assert prior is not None and prior["status"] == "skipped"
    assert (
        db.get_prior_resolution(
            "internal",
            original_id="asset-legacy-min",
            action_type="photo_convert",
            profile_id=prof.id,
            settings_sig=sig_heic85,
            min_savings_percent=0.0,
        )
        is None
    )

    # Changed quality (Q70) -> asset-larger becomes eligible again!
    assert (
        db.get_prior_resolution(
            "internal",
            original_id="asset-larger",
            action_type="photo_convert",
            profile_id=prof.id,
            settings_sig=sig_heic70,
            min_savings_percent=0.0,
        )
        is None
    )

    # ScanManager hides asset-larger and asset-done by default, keeping asset-new & asset-legacy-min
    mgr = ScanManager(db=db)
    raw_cands = [
        {"id": "asset-larger", "user_name": "UserA", "original_path": "larger.jpg", "media_type": "photo", "eligible_convert": True, "eligible_live_strip": False},
        {"id": "asset-done", "user_name": "UserA", "original_path": "done.jpg", "media_type": "photo", "eligible_convert": True, "eligible_live_strip": False},
        {"id": "asset-legacy-min", "user_name": "UserA", "original_path": "legacy_min.jpg", "media_type": "photo", "eligible_convert": True, "eligible_live_strip": False},
        {"id": "asset-new", "user_name": "UserA", "original_path": "new.jpg", "media_type": "photo", "eligible_convert": True, "eligible_live_strip": False},
    ]
    st_default = ScanState(mode="internal")
    filtered = mgr._filter_resolved_candidates(st_default, raw_cands, "internal", prof, 0.0, include_previously_skipped=False)
    assert [c["id"] for c in filtered] == ["asset-legacy-min", "asset-new"]
    assert st_default.skipped_history_count == 2

    # When include_previously_skipped=True, asset-larger surfaces with badge info while asset-done stays hidden
    st_inc = ScanState(mode="internal")
    filtered_inc = mgr._filter_resolved_candidates(st_inc, [dict(c) for c in raw_cands], "internal", prof, 0.0, include_previously_skipped=True)
    assert [c["id"] for c in filtered_inc] == ["asset-larger", "asset-legacy-min", "asset-new"]
    assert filtered_inc[0]["previously_skipped"] is True
    assert "6.8% larger" in filtered_inc[0]["skip_reason"]
    assert st_inc.skipped_history_count == 1
    db.close()


def test_smb_walk_files_preserves_cache_and_reads_smb_info() -> None:
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import patch

    from backend.config import ExternalSourceConfig
    from backend.external_source import SmbBackend

    backend = SmbBackend(
        ExternalSourceConfig(
            name="NAS",
            source_type="smb",
            smb_host="192.168.1.50",
            smb_share="Photos",
            smb_username="pi",
            smb_password="secret",
        )
    )

    dt = datetime(2025, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    class _FakeEntry:
        def __init__(self, name: str, size: int) -> None:
            self.name = name
            self.smb_info = SimpleNamespace(end_of_file=size, last_write_time=dt)

        def is_dir(self) -> bool:
            return False

        def stat(self) -> object:
            raise AssertionError("entry.stat() must not be called when smb_info is present")

    reset_calls: list[object] = []
    seen_caches: list[object] = []

    with (
        patch.object(
            SmbBackend,
            "_scandir_compat",
            side_effect=lambda unc, *, fresh=False, connection_cache=None: (
                seen_caches.append(connection_cache) or [_FakeEntry("IMG_0001.JPG", 4321)]
            ),
        ),
        patch("smbclient.reset_connection_cache", side_effect=lambda **kw: reset_calls.append(kw.get("connection_cache"))),
    ):
        entries = backend.walk_files([])

    assert len(entries) == 1
    assert entries[0].name == "IMG_0001.JPG"
    assert entries[0].size_bytes == 4321
    assert entries[0].mtime == dt.timestamp()
    # Caller-managed walk_cache was shared across scandir and cleaned up exactly once in finally
    assert isinstance(seen_caches[0], dict)
    assert len(reset_calls) == 1
    assert reset_calls[0] is seen_caches[0]


def test_external_scan_unpaired_mov_does_not_raise_safety_warning_keyerror(tmp_path: Path) -> None:
    import os
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from backend.config import ExternalSourceConfig
    from backend.external_source import check_external_live_photo_safety, scan_external_candidates

    src_dir = tmp_path / "ext"
    src_dir.mkdir()
    mov_file = src_dir / "STANDALONE_TRIP.MOV"
    mov_file.write_bytes(b"fake mov bytes")
    old_ts = datetime(2022, 1, 1, tzinfo=timezone.utc).timestamp()
    os.utime(mov_file, (old_ts, old_ts))

    src = ExternalSourceConfig(name="Local", source_type="volume", volume_path=str(src_dir))
    prof = get_builtin_profiles()[0].model_copy(deep=True)
    cands = scan_external_candidates(src, global_age_days=365, profile=prof, temp_dir=tmp_path / ".temp")
    assert len(cands) == 1
    assert cands[0]["filename"] == "STANDALONE_TRIP.MOV"
    assert cands[0]["safety_warning"] == ""

    res = check_external_live_photo_safety(
        mov_entry=SimpleNamespace(name="OTHER.jpg", rel_path="OTHER.jpg"),
        folder_entries={},
        paired_extensions=[".jpg"],
        max_duration_sec=5.0,
        duration_probe_fn=lambda _: 1.0,
    )
    assert res["safety_warning"] == ""


def test_external_mov_probe_cache_duplicate_detector_and_rich_webhooks(tmp_path: Path) -> None:
    import os
    from datetime import datetime, timezone
    from unittest.mock import patch

    from backend.cli import build_parser
    from backend.config import ExternalSourceConfig
    from backend.database import Database
    from backend.external_source import VolumeBackend, scan_external_candidates
    from backend.pipeline import build_webhook_request

    src_dir = tmp_path / "ext_cache"
    src_dir.mkdir()
    still = src_dir / "IMG_1001.HEIC"
    still.write_bytes(b"heic")
    mov = src_dir / "IMG_1001.MOV"
    mov.write_bytes(b"mov-v1")
    # Duplicate pre-existing converted video + original video
    orig_vid = src_dir / "TRIP.MOV"
    orig_vid.write_bytes(b"orig-trip-video")
    dup_vid = src_dir / "TRIP_h265.mp4"
    dup_vid.write_bytes(b"converted-trip-video")

    old_ts = datetime(2022, 1, 1, tzinfo=timezone.utc).timestamp()
    for p in (still, mov, orig_vid, dup_vid):
        os.utime(p, (old_ts, old_ts))

    src = ExternalSourceConfig(id="ext-cache-test", name="CacheTest", source_type="volume", volume_path=str(src_dir))
    prof = get_builtin_profiles()[0].model_copy(deep=True)
    db = Database(tmp_path / "cache.db")

    probe_calls = 0

    def _fake_probe(_path: Path) -> float:
        nonlocal probe_calls
        probe_calls += 1
        return 2.4

    with patch("backend.external_source.probe_video_duration", side_effect=_fake_probe):
        cands1 = scan_external_candidates(src, 365, prof, tmp_path / ".temp", db=db)
        assert probe_calls == 1
        # Second scan with unchanged size & mtime hits SQLite cache -> 0 ffprobe calls!
        cands2 = scan_external_candidates(src, 365, prof, tmp_path / ".temp", db=db)
        assert probe_calls == 1
        # Changing file size invalidates cached probe entry
        mov.write_bytes(b"mov-v2-modified-size")
        os.utime(mov, (old_ts, old_ts))
        scan_external_candidates(src, 365, prof, tmp_path / ".temp", db=db)
        assert probe_calls == 2

    # Duplicate pair detector identifies TRIP.MOV <-> TRIP_h265.mp4
    dup_items = [c for c in cands1 if c.get("duplicate_output_exists")]
    assert len(dup_items) == 1
    assert dup_items[0]["original_path"] == "TRIP.MOV"
    assert dup_items[0]["duplicate_output_path"] == "TRIP_h265.mp4"
    assert len(cands2) == len(cands1)

    # Rich webhook formatting for Discord, Slack, ntfy, and Home Assistant
    ctx = {"status": "completed", "mode": "internal", "succeeded": 4, "skipped": 1, "failed": 0, "bytes_saved": 50_000_000}
    d_json, _, _ = build_webhook_request("https://discord.com/api/webhooks/123/abc", ctx)
    assert d_json and "embeds" in d_json
    s_json, _, _ = build_webhook_request("https://hooks.slack.com/services/T/B/X", ctx)
    assert s_json and "text" in s_json
    n_json, n_raw, n_hdr = build_webhook_request("https://ntfy.sh/immichslim_topic", ctx)
    assert n_json is None and n_raw is not None and "Title" in n_hdr
    h_json, _, _ = build_webhook_request("http://homeassistant.local:8123/api/webhook/immichslim", ctx)
    assert h_json and h_json["saved_human"] and h_json["event"] == "immichslim_job_completed"

    # CLI parser accepts --include-skipped
    parsed = build_parser().parse_args(["run", "--mode", "external", "--include-skipped", "--limit", "10"])
    assert parsed.include_skipped is True and parsed.limit == 10
    vb = VolumeBackend(src_dir)
    assert vb.exists("TRIP_h265.mp4")
    db.close()
