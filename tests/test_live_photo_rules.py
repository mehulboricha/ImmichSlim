"""Tests for Live Photo independent age rules and External double-safety checks."""

from datetime import datetime, timedelta, timezone

from backend.config import (
    ConversionProfile,
    ImmichUserConfig,
    LivePhotoOptions,
    resolve_live_photo_age_days,
)
from backend.external_source import RemoteFileEntry, check_external_live_photo_safety
from backend.immich_client import classify_internal_candidates


def test_live_photo_independent_age_modes() -> None:
    assert resolve_live_photo_age_days(365, LivePhotoOptions(age_mode="same_as_global")) == 365
    assert resolve_live_photo_age_days(365, LivePhotoOptions(age_mode="immediate")) == 0
    assert resolve_live_photo_age_days(365, LivePhotoOptions(age_mode="custom_days", custom_age_days=45)) == 45


def test_internal_strict_filter_and_independent_live_age() -> None:
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    recent_5d = (now - timedelta(days=5)).isoformat()
    old_400d = (now - timedelta(days=400)).isoformat()

    user = ImmichUserConfig(id="u1", name="Alice", server_url="http://localhost:2283", api_key="k")
    profile = ConversionProfile(
        id="p1",
        name="Test",
        live_photo=LivePhotoOptions(policy="strip", age_mode="immediate"),
    )

    assets = [
        # Recent 5-day-old Live Photo -> eligible for live strip (0 days), NOT convert (365d)
        {
            "id": "still-1",
            "type": "IMAGE",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "IMG_0001.HEIC",
            "localDateTime": recent_5d,
            "livePhotoVideoId": "mov-1",
            "exifInfo": {"fileSizeInByte": 2_000_000},
        },
        {
            "id": "mov-1",
            "type": "VIDEO",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "IMG_0001.MOV",
            "localDateTime": recent_5d,
            "exifInfo": {"fileSizeInByte": 3_500_000},
        },
        # Recent 5-day-old regular JPEG -> NOT eligible (under 365d)
        {
            "id": "still-2",
            "type": "IMAGE",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "IMG_0002.JPG",
            "localDateTime": recent_5d,
            "exifInfo": {"fileSizeInByte": 4_000_000},
        },
        # External asset -> MUST be strictly excluded
        {
            "id": "ext-1",
            "type": "IMAGE",
            "isExternal": True,
            "isTrashed": False,
            "originalFileName": "EXT_0003.JPG",
            "localDateTime": old_400d,
            "exifInfo": {"fileSizeInByte": 5_000_000},
        },
        # Old 400-day internal JPG -> eligible for conversion
        {
            "id": "still-4",
            "type": "IMAGE",
            "isExternal": False,
            "isTrashed": False,
            "originalFileName": "IMG_0004.JPG",
            "localDateTime": old_400d,
            "exifInfo": {"fileSizeInByte": 6_000_000},
        },
    ]

    cands = classify_internal_candidates(assets, user, global_age_days=365, profile=profile, now=now)
    by_id = {c["id"]: c for c in cands}

    assert "ext-1" not in by_id
    assert "mov-1" not in by_id  # Companion handled via parent still-1
    assert "still-2" not in by_id

    assert "still-1" in by_id
    assert by_id["still-1"]["eligible_live_strip"] is True
    assert by_id["still-1"]["eligible_convert"] is False
    assert by_id["still-1"]["live_photo_video_size"] == 3_500_000

    assert "still-4" in by_id
    assert by_id["still-4"]["eligible_convert"] is True


def test_external_live_photo_double_safety_pairing_and_duration() -> None:
    folder_entries = {
        "img_1234.heic": RemoteFileEntry("2024/IMG_1234.HEIC", "IMG_1234.HEIC", 2_000_000, 0.0, "2024"),
        "img_1234.mov": RemoteFileEntry("2024/IMG_1234.MOV", "IMG_1234.MOV", 3_000_000, 0.0, "2024"),
        "img_9999.jpg": RemoteFileEntry("2024/IMG_9999.jpg", "IMG_9999.jpg", 2_000_000, 0.0, "2024"),
        "img_9999.mov": RemoteFileEntry("2024/IMG_9999.MOV", "IMG_9999.MOV", 45_000_000, 0.0, "2024"),
        "standalone.mov": RemoteFileEntry("2024/standalone.mov", "standalone.mov", 50_000_000, 0.0, "2024"),
    }

    # Case 1: Paired + short duration (2.7s <= 5.0s) -> verified Live Photo
    res_ok = check_external_live_photo_safety(
        folder_entries["img_1234.mov"],
        folder_entries,
        [".heic", ".heif", ".jpg", ".jpeg"],
        5.0,
        lambda _e: 2.7,
    )
    assert res_ok["is_verified_live_photo"] is True
    assert res_ok["paired_still"] == "IMG_1234.HEIC"
    assert "2.7s <= 5.0s" in res_ok["safety_badge"]

    # Case 2: Paired + long duration (42.1s > 5.0s) -> REJECTED with safety warning!
    res_long = check_external_live_photo_safety(
        folder_entries["img_9999.mov"],
        folder_entries,
        [".heic", ".heif", ".jpg", ".jpeg"],
        5.0,
        lambda _e: 42.1,
    )
    assert res_long["is_paired"] is True
    assert res_long["is_verified_live_photo"] is False
    assert "42.1s > 5.0s" in res_long["safety_warning"]

    # Case 3: Unpaired .mov -> not a Live Photo
    res_unpaired = check_external_live_photo_safety(
        folder_entries["standalone.mov"],
        folder_entries,
        [".heic", ".heif", ".jpg", ".jpeg"],
        5.0,
        lambda _e: 2.0,
    )
    assert res_unpaired["is_paired"] is False
    assert res_unpaired["is_verified_live_photo"] is False
