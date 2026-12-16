"""Tests for metadata extraction, timezone preservation, and post-conversion verification."""

import shutil
import subprocess
from pathlib import Path

import pytest

from backend.config import VideoConversionOptions
from backend.media_engine import (
    ExifToolRunner,
    convert_video,
    extract_creation_datetime,
    extract_gps,
    probe_media,
    verify_converted_media,
)


def test_extract_creation_datetime_and_gps() -> None:
    meta = {
        "QuickTime:CreationDate": "2024:08:15 14:22:10+05:30",
        "QuickTime:CreateDate": "2024:08:15 08:52:10",
        "EXIF:GPSLatitude": 37.7749,
        "EXIF:GPSLongitude": -122.4194,
    }
    dt_str, tag = extract_creation_datetime(meta)
    assert dt_str == "2024:08:15 14:22:10+05:30"
    assert tag == "QuickTime:CreationDate"
    assert extract_gps(meta) == (37.7749, -122.4194)


def test_verify_converted_media_detects_mismatches(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("exiftool"):
        pytest.skip("ffmpeg or exiftool not installed")

    src = tmp_path / "src.mp4"
    dst = tmp_path / "dst.mp4"
    # Generate a tiny 2s test video
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x240:rate=24",
            "-c:v",
            "libx264",
            str(src),
        ],
        check=True,
        capture_output=True,
    )

    et = ExifToolRunner()
    try:
        et.execute(
            [
                "-QuickTime:CreationDate=2024:05:10 11:20:30+05:30",
                "-Keys:GPSCoordinates=19.0760, 72.8777",
                "-overwrite_original",
                str(src),
            ]
        )

        # Convert using software x265 (guaranteed available on both macOS & Linux CI)
        opts = VideoConversionOptions(
            target_codec="h265",
            encoder_engine="software",
            crf=28,
            software_preset="fast",
            max_resolution="original",
            audio_mode="copy",
        )
        probe = probe_media(src)
        convert_video(src, dst, opts, probe=probe, exiftool=et)

        ver = verify_converted_media(src, dst, "video", exiftool=et, orig_probe=probe)
        assert ver.ok is True, ver.reason

        # Tamper creation date on dst to verify verification catches timezone/date shifts
        et.execute(["-QuickTime:CreationDate=2020:01:01 00:00:00+00:00", "-overwrite_original", str(dst)])
        bad_ver = verify_converted_media(src, dst, "video", exiftool=et, orig_probe=probe)
        assert bad_ver.ok is False
        assert "Creation date mismatch" in bad_ver.reason
    finally:
        et.shutdown()


def test_exiftool_copy_metadata_allows_unchanged_and_rejects_errors(tmp_path: Path) -> None:
    from unittest.mock import patch

    et = ExifToolRunner()
    src = tmp_path / "a.jpg"
    dst = tmp_path / "b.heic"
    src.write_bytes(b"a")
    dst.write_bytes(b"b")

    with patch.object(et, "execute", return_value="    0 image files updated\n    1 image files unchanged\n"):
        et.copy_metadata(src, dst)

    with patch.object(et, "execute", return_value="    0 image files updated\n    1 files weren't updated due to errors\n"):
        try:
            et.copy_metadata(src, dst)
            raise AssertionError("Expected RuntimeError when ExifTool reports errors")
        except RuntimeError as exc:
            assert "ExifTool failed to copy metadata" in str(exc)
