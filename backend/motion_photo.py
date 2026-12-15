"""Android Motion Photo (.MP.jpg / embedded MP4) detection and safe stripping."""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from backend.media_engine import ExifToolRunner, get_exiftool

JPEG_SOI = b"\xff\xd8"
MP4_FTYP = b"ftyp"
VALID_MP4_BRANDS = {b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"qt  ", b"M4V ", b"M4A "}


def _find_outer_jpeg_eoi(data: bytes) -> int | None:
    """Walk outer JPEG markers from SOI (0xFFD8) to find the true outer EOI (0xFFD9) byte end.

    Skips APP1/EXIF payload segments cleanly so embedded EXIF thumbnails never trigger false EOIs.
    """
    n = len(data)
    if n < 4 or not data.startswith(JPEG_SOI):
        return None
    pos = 2
    while pos < n - 1:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            return None
        marker = data[pos]
        pos += 1

        if marker == 0xD9:  # EOI
            return pos
        if marker == 0x00 or (0xD0 <= marker <= 0xD7) or marker == 0xD8:
            continue
        if marker == 0xDA:  # SOS: skip header then scan entropy stream for unstuffed EOI
            if pos + 2 > n:
                return None
            seg_len = int.from_bytes(data[pos : pos + 2], "big")
            pos += seg_len
            while pos < n - 1:
                idx = data.find(b"\xff", pos)
                if idx == -1 or idx + 1 >= n:
                    return None
                nxt = data[idx + 1]
                if nxt == 0x00 or (0xD0 <= nxt <= 0xD7) or nxt == 0xFF:
                    pos = idx + 2
                    continue
                if nxt == 0xD9:
                    return idx + 2
                pos = idx + 2
            return None

        # Standard marker with 2-byte big-endian length (includes APP1 EXIF & thumbnails)
        if pos + 2 > n:
            return None
        seg_len = int.from_bytes(data[pos : pos + 2], "big")
        if seg_len < 2:
            return None
        pos += seg_len
    return None


def _is_valid_mp4_header(data: bytes, offset: int) -> bool:
    if offset < 0 or offset + 12 > len(data):
        return False
    box_size = int.from_bytes(data[offset : offset + 4], "big")
    if not (16 <= box_size <= 128):
        return False
    if data[offset + 4 : offset + 8] != MP4_FTYP:
        return False
    brand = data[offset + 8 : offset + 12]
    return brand in VALID_MP4_BRANDS


def _find_embedded_mp4_offset(data: bytes, exif_offset: int | None = None) -> int | None:
    """Locate the exact byte offset where an embedded MP4 begins after the outer JPEG EOI."""
    outer_eoi = _find_outer_jpeg_eoi(data)
    if outer_eoi is None:
        return None

    # 1. Check ExifTool-reported offset from end of file (must align near outer EOI and have valid MP4 header)
    if exif_offset and 0 < exif_offset < len(data):
        candidate = len(data) - exif_offset
        if candidate >= outer_eoi and _is_valid_mp4_header(data, candidate):
            return outer_eoi

    # 2. Check directly after the true outer JPEG EOI (with up to 64 bytes padding)
    for delta in range(0, 65):
        if _is_valid_mp4_header(data, outer_eoi + delta):
            return outer_eoi

    return None


def detect_android_motion_photo(
    path: Path,
    exiftool: ExifToolRunner | None = None,
) -> dict[str, Any] | None:
    """Detect whether a JPEG is an Android Motion Photo with an embedded trailing MP4."""
    if path.suffix.lower() not in (".jpg", ".jpeg"):
        return None
    if not path.exists() or not path.is_file():
        return None

    size = path.stat().st_size
    if size < 64:
        return None

    data = path.read_bytes()
    if not data.startswith(JPEG_SOI):
        return None

    exif_offset: int | None = None
    has_gcamera_tag = False
    et = exiftool or get_exiftool()
    if shutil.which("exiftool"):
        try:
            meta = et.read_metadata(path)
            for k, v in meta.items():
                kl = k.lower()
                if kl.endswith(":motionphoto") and str(v) in ("1", "True", "true"):
                    has_gcamera_tag = True
                elif kl.endswith(":microvideo") and str(v) in ("1", "True", "true"):
                    has_gcamera_tag = True
                elif kl.endswith((":microvideooffset", ":motionphotovideooffset")):
                    try:
                        exif_offset = int(v)
                    except (ValueError, TypeError):
                        pass
        except Exception:
            pass

    split_offset = _find_embedded_mp4_offset(data, exif_offset=exif_offset)
    if split_offset is None:
        return None

    embedded_bytes = size - split_offset
    if embedded_bytes <= 1024:
        return None

    # Verify the still slice alone is a 100% valid decodable JPEG before ever reporting it strippable
    try:
        with Image.open(io.BytesIO(data[:split_offset])) as im:
            im.load()
            if im.width <= 0 or im.height <= 0:
                return None
    except Exception:
        return None

    return {
        "is_motion_photo": True,
        "split_offset": split_offset,
        "still_bytes": split_offset,
        "embedded_video_bytes": embedded_bytes,
        "has_gcamera_tag": has_gcamera_tag,
    }


def strip_android_motion_photo(
    src_path: Path,
    dst_path: Path,
    exiftool: ExifToolRunner | None = None,
) -> dict[str, Any]:
    """Strip the embedded MP4 from an Android Motion Photo, leaving a verified clean JPEG."""
    info = detect_android_motion_photo(src_path, exiftool=exiftool)
    if not info:
        raise ValueError(f"{src_path.name} is not a valid Android Motion Photo")

    split_offset = int(info["split_offset"])
    data = src_path.read_bytes()
    still_data = data[:split_offset]

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    dst_path.write_bytes(still_data)

    # Full pixel decode verification
    with Image.open(dst_path) as im:
        im.load()
        if im.width <= 0 or im.height <= 0:
            raise RuntimeError(f"Stripped JPEG {dst_path.name} has invalid dimensions")

    # Clear MotionPhoto / MicroVideo XMP tags while preserving EXIF/GPS/dates
    et = exiftool or get_exiftool()
    if shutil.which("exiftool"):
        et.execute(
            [
                "-XMP-GCamera:MotionPhoto=",
                "-XMP-GCamera:MotionPhotoVersion=",
                "-XMP-GCamera:MotionPhotoPresentationTimestampUs=",
                "-XMP-GCamera:MicroVideo=",
                "-XMP-GCamera:MicroVideoVersion=",
                "-XMP-GCamera:MicroVideoOffset=",
                "-XMP-GCamera:MicroVideoPresentationTimestampUs=",
                "-overwrite_original",
                str(dst_path),
            ]
        )

    return {
        "still_bytes": dst_path.stat().st_size,
        "stripped_video_bytes": len(data) - dst_path.stat().st_size,
    }
