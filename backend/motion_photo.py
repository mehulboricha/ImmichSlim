"""Android Motion Photo (.MP.jpg / embedded MP4) detection and safe stripping."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from backend.media_engine import ExifToolRunner, get_exiftool

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
MP4_FTYP = b"ftyp"


def _find_embedded_mp4_offset(data: bytes, exif_offset: int | None = None) -> int | None:
    """Locate the byte offset where an embedded MP4 begins inside a Motion Photo JPEG."""
    if not data.startswith(JPEG_SOI):
        return None

    # 1. Check ExifTool-reported offset from end of file (MicroVideoOffset / MotionPhotoVideoOffset)
    if exif_offset and 0 < exif_offset < len(data):
        candidate = len(data) - exif_offset
        if candidate > 8 and data[candidate + 4 : candidate + 8] == MP4_FTYP:
            return candidate

    # 2. Scan for 'ftyp' MP4 box following a JPEG EOI marker (0xFFD9)
    search_pos = 2
    while True:
        ftyp_idx = data.find(MP4_FTYP, search_pos)
        if ftyp_idx == -1:
            break
        box_start = ftyp_idx - 4
        if box_start >= 2:
            # Verify an EOI marker exists immediately before or upstream of box_start
            eoi_idx = data.rfind(JPEG_EOI, 0, box_start + 2)
            if eoi_idx != -1 and (box_start - (eoi_idx + 2)) <= 64:
                return eoi_idx + 2
        search_pos = ftyp_idx + 4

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
    if size < 16:
        return None

    # Quick byte scan first (avoids unnecessary exiftool calls on normal JPEGs)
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

    # Verify stripped JPEG opens & decodes cleanly
    with Image.open(dst_path) as im:
        im.verify()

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
