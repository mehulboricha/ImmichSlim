"""System health and dependency pre-flight checker."""

from __future__ import annotations

import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _run_quick(cmd: list[str]) -> tuple[bool, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        out = (res.stdout or res.stderr or "").strip()
        return res.returncode == 0, out.splitlines()[0] if out else ""
    except Exception as exc:
        return False, str(exc)


def check_preflight(temp_dir: Path) -> dict[str, Any]:
    """Inspect OS, Apple Silicon hardware encoders, CLI dependencies, and disk health."""
    sys_name = platform.system()
    machine = platform.machine()
    is_macos = sys_name == "Darwin"
    is_apple_silicon = is_macos and machine == "arm64"

    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    exiftool_path = shutil.which("exiftool")
    sips_path = shutil.which("sips") if is_macos else None
    avifenc_path = shutil.which("avifenc")

    encoders_out = ""
    if ffmpeg_path:
        ok, _ = _run_quick([ffmpeg_path, "-version"])
        res = subprocess.run([ffmpeg_path, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=5)
        encoders_out = res.stdout or ""

    has_hevc_vt = "hevc_videotoolbox" in encoders_out
    has_h264_vt = "h264_videotoolbox" in encoders_out
    has_libx265 = "libx265" in encoders_out
    has_libsvtav1 = "libsvtav1" in encoders_out
    has_libx264 = "libx264" in encoders_out

    pillow_heif_ok = False
    try:
        import pillow_heif  # noqa: F401
        pillow_heif_ok = True
    except ImportError:
        pass

    smb_ok = False
    try:
        import smbclient  # noqa: F401
        smb_ok = True
    except ImportError:
        pass

    asyncssh_ok = False
    try:
        import asyncssh  # noqa: F401
        asyncssh_ok = True
    except ImportError:
        pass

    temp_dir.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(temp_dir)
    free_gb = round(disk.free / (1024**3), 2)

    _, ffmpeg_ver = _run_quick([ffmpeg_path, "-version"]) if ffmpeg_path else (False, "missing")
    _, exif_ver = _run_quick([exiftool_path, "-ver"]) if exiftool_path else (False, "missing")

    exif_ok = bool(exiftool_path)
    exif_detail = f"v{exif_ver}" if exiftool_path else "not found"
    exif_warning = False
    if exiftool_path and exif_ver:
        try:
            parts = tuple(int(p) for p in exif_ver.strip().split(".")[:2])
            if parts < (13, 69):
                exif_warning = True
                exif_detail = f"v{exif_ver} (< 13.69 security CVE — run: brew upgrade exiftool)"
        except ValueError:
            pass

    checks = [
        {"name": "ffmpeg", "ok": bool(ffmpeg_path), "detail": ffmpeg_ver or "not found", "required": True},
        {"name": "ffprobe", "ok": bool(ffprobe_path), "detail": ffprobe_path or "not found", "required": True},
        {"name": "exiftool", "ok": exif_ok, "warning": exif_warning, "detail": exif_detail, "required": True},
        {"name": "hevc_videotoolbox", "ok": has_hevc_vt, "detail": "Apple Hardware HEVC" if has_hevc_vt else "Unavailable (will use libx265)", "required": False},
        {"name": "h264_videotoolbox", "ok": has_h264_vt, "detail": "Apple Hardware H.264" if has_h264_vt else "Unavailable (will use libx264)", "required": False},
        {"name": "sips", "ok": bool(sips_path), "detail": sips_path or "macOS only (Pillow/pillow-heif fallback)", "required": False},
        {"name": "pillow-heif", "ok": pillow_heif_ok, "detail": "Installed" if pillow_heif_ok else "Not installed", "required": False},
        {"name": "libsvtav1", "ok": has_libsvtav1, "detail": "Available" if has_libsvtav1 else "Unavailable", "required": False},
        {"name": "libx265", "ok": has_libx265, "detail": "Available" if has_libx265 else "Unavailable", "required": False},
        {"name": "libx264", "ok": has_libx264, "detail": "Available" if has_libx264 else "Unavailable", "required": False},
        {"name": "smbprotocol", "ok": smb_ok, "detail": "Installed" if smb_ok else "Not installed", "required": False},
        {"name": "asyncssh", "ok": asyncssh_ok, "detail": "Installed" if asyncssh_ok else "Not installed", "required": False},
        {"name": "avifenc", "ok": bool(avifenc_path), "detail": avifenc_path or "Optional (Pillow AVIF fallback)", "required": False},
    ]

    all_required_ok = all(c["ok"] for c in checks if c["required"])

    return {
        "os": sys_name,
        "arch": machine,
        "is_macos": is_macos,
        "is_apple_silicon": is_apple_silicon,
        "default_video_encoder": "hevc_videotoolbox" if (is_macos and has_hevc_vt) else "libx265",
        "default_photo_engine": "sips" if (is_macos and sips_path) else "pillow-heif",
        "temp_free_gb": free_gb,
        "healthy": all_required_ok,
        "checks": checks,
    }
