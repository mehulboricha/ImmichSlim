"""Native media conversion, ffprobe HDR inspection, ExifTool -stay_open, and verification engine."""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.config import (
    ConversionProfile,
    PhotoConversionOptions,
    VideoConversionOptions,
    get_photo_max_dimension,
    get_video_max_height,
)


@dataclass
class MediaProbe:
    path: Path
    size_bytes: int = 0
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    codec_name: str = ""
    pix_fmt: str = ""
    bit_depth: int = 8
    color_primaries: str = ""
    color_transfer: str = ""
    color_space: str = ""
    is_hdr: bool = False
    hdr_format: str = "SDR"
    has_dolby_vision: bool = False
    rotation: int = 0
    display_width: int = 0
    display_height: int = 0
    bitrate_bps: int = 0
    audio_codec: str = ""
    audio_channels: int = 0
    raw_streams: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "size_bytes": self.size_bytes,
            "duration_sec": round(self.duration_sec, 3),
            "width": self.width,
            "height": self.height,
            "display_width": self.display_width or self.width,
            "display_height": self.display_height or self.height,
            "rotation": self.rotation,
            "bitrate_bps": self.bitrate_bps,
            "fps": round(self.fps, 2),
            "codec": self.codec_name,
            "pix_fmt": self.pix_fmt,
            "bit_depth": self.bit_depth,
            "color_primaries": self.color_primaries,
            "color_transfer": self.color_transfer,
            "color_space": self.color_space,
            "is_hdr": self.is_hdr,
            "hdr_format": self.hdr_format,
            "has_dolby_vision": self.has_dolby_vision,
            "audio_codec": self.audio_codec,
        }


@dataclass
class VerificationResult:
    ok: bool
    reason: str = ""
    checks: dict[str, Any] = field(default_factory=dict)


@lru_cache(maxsize=1)
def _ffmpeg_capabilities() -> dict[str, Any]:
    ffmpeg_bin = shutil.which("ffmpeg")
    encoders_out = ""
    filters_out = ""
    if ffmpeg_bin:
        try:
            encoders_out = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout
            filters_out = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-filters"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout
        except Exception:
            pass
    return {
        "ffmpeg": ffmpeg_bin,
        "ffprobe": shutil.which("ffprobe"),
        "exiftool": shutil.which("exiftool"),
        "sips": shutil.which("sips") if platform.system() == "Darwin" else None,
        "avifenc": shutil.which("avifenc"),
        "is_macos": platform.system() == "Darwin",
        "is_apple_silicon": platform.system() == "Darwin" and platform.machine() == "arm64",
        "hevc_videotoolbox": "hevc_videotoolbox" in encoders_out,
        "h264_videotoolbox": "h264_videotoolbox" in encoders_out,
        "libx265": "libx265" in encoders_out,
        "libsvtav1": "libsvtav1" in encoders_out,
        "libx264": "libx264" in encoders_out,
        "has_zscale": " zscale " in filters_out,
        "has_tonemap": " tonemap " in filters_out,
        "has_colorspace": " colorspace " in filters_out,
    }


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        try:
            den = float(den_s)
            return float(num_s) / den if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def probe_media(path: Path) -> MediaProbe:
    """Run ffprobe on a photo or video and detect resolution, duration, FPS, and HDR/DV status."""
    caps = _ffmpeg_capabilities()
    ffprobe_bin = caps["ffprobe"] or "ffprobe"
    size_bytes = path.stat().st_size if path.exists() else 0

    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path.name}: {res.stderr.strip()}")

    data = json.loads(res.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = float(fmt.get("duration") or (video_stream or {}).get("duration") or 0.0)
    width = int((video_stream or {}).get("width") or 0)
    height = int((video_stream or {}).get("height") or 0)
    fps = _parse_fps((video_stream or {}).get("avg_frame_rate") or (video_stream or {}).get("r_frame_rate"))
    codec_name = str((video_stream or {}).get("codec_name") or "")
    pix_fmt = str((video_stream or {}).get("pix_fmt") or "")
    primaries = str((video_stream or {}).get("color_primaries") or "")
    trc = str((video_stream or {}).get("color_transfer") or "")
    space = str((video_stream or {}).get("color_space") or "")
    bits_raw = str((video_stream or {}).get("bits_per_raw_sample") or "")

    # Respect rotation side-data/tags so portrait videos report logical display width/height accurately
    side_data = (video_stream or {}).get("side_data_list") or []
    has_dovi = any("dovi" in str(sd.get("side_data_type", "")).lower() or "dolby" in str(sd.get("side_data_type", "")).lower() for sd in side_data)
    rot_val: Any = None
    for sd in side_data:
        if sd.get("rotation") is not None:
            rot_val = sd.get("rotation")
            break
    if rot_val is None:
        rot_val = ((video_stream or {}).get("tags") or {}).get("rotate")
    rotation = 0
    if rot_val is not None:
        try:
            rotation = abs(int(round(float(rot_val)))) % 360
        except (TypeError, ValueError):
            rotation = 0
    if rotation in (90, 270):
        display_width, display_height = height, width
    else:
        display_width, display_height = width, height

    raw_bitrate = fmt.get("bit_rate") or (video_stream or {}).get("bit_rate")
    try:
        bitrate_bps = int(raw_bitrate) if raw_bitrate else 0
    except (TypeError, ValueError):
        bitrate_bps = 0
    if bitrate_bps <= 0 and duration > 0 and size_bytes > 0:
        bitrate_bps = int((size_bytes * 8.0) / duration)

    bit_depth = 10 if (bits_raw == "10" or "10le" in pix_fmt or "p010" in pix_fmt) else 8
    is_hdr = bool(
        has_dovi
        or bit_depth >= 10
        or trc in ("arib-std-b67", "smpte2084")
        or primaries == "bt2020"
    )
    if has_dovi:
        hdr_format = "Dolby Vision"
    elif trc == "arib-std-b67":
        hdr_format = "HLG"
    elif trc == "smpte2084":
        hdr_format = "HDR10 (PQ)"
    elif is_hdr:
        hdr_format = "10-bit BT.2020"
    else:
        hdr_format = "SDR"

    return MediaProbe(
        path=path,
        size_bytes=size_bytes,
        duration_sec=duration,
        width=width,
        height=height,
        fps=fps,
        codec_name=codec_name,
        pix_fmt=pix_fmt,
        bit_depth=bit_depth,
        color_primaries=primaries,
        color_transfer=trc,
        color_space=space,
        is_hdr=is_hdr,
        hdr_format=hdr_format,
        has_dolby_vision=has_dovi,
        rotation=rotation,
        display_width=display_width,
        display_height=display_height,
        bitrate_bps=bitrate_bps,
        audio_codec=str((audio_stream or {}).get("codec_name") or ""),
        audio_channels=int((audio_stream or {}).get("channels") or 0),
        raw_streams=streams,
    )


def probe_video_duration(path: Path) -> float:
    """Fast ffprobe duration check for External Library Live Photo safety guard."""
    caps = _ffmpeg_capabilities()
    ffprobe_bin = caps["ffprobe"] or "ffprobe"
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe duration failed for {path.name}: {res.stderr.strip()}")
    val = res.stdout.strip()
    if not val:
        raise RuntimeError(f"Empty duration returned for {path.name}")
    return float(val)


class ExifToolRunner:
    """Persistent exiftool -stay_open wrapper for fast batch metadata reads & writes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._sentinel_counter = 0

    def _ensure_proc(self) -> subprocess.Popen[bytes]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        exiftool_bin = shutil.which("exiftool")
        if not exiftool_bin:
            raise RuntimeError("exiftool is not installed or not in PATH")
        self._proc = subprocess.Popen(
            [exiftool_bin, "-stay_open", "True", "-@", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return self._proc

    def execute(self, args: list[str]) -> str:
        """Execute an exiftool command through the persistent -stay_open process (with 1 auto-respawn)."""
        with self._lock:
            for attempt in range(2):
                proc = self._ensure_proc()
                assert proc.stdin is not None and proc.stdout is not None
                self._sentinel_counter += 1
                sentinel = f"{{ready{self._sentinel_counter}}}"
                payload_lines = [*args, f"-execute{self._sentinel_counter}"]
                payload = ("\n".join(payload_lines) + "\n").encode("utf-8")
                try:
                    proc.stdin.write(payload)
                    proc.stdin.flush()
                except OSError:
                    self._proc = None
                    if attempt == 0:
                        continue
                    raise

                out_chunks: list[bytes] = []
                sentinel_bytes = sentinel.encode("utf-8")
                exited = False
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        self._proc = None
                        exited = True
                        break
                    if sentinel_bytes in line:
                        break
                    out_chunks.append(line)
                if exited:
                    if attempt == 0:
                        continue
                    raise RuntimeError("exiftool -stay_open process exited unexpectedly")
                return b"".join(out_chunks).decode("utf-8", errors="replace")
            raise RuntimeError("exiftool execution failed")

    def shutdown(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    assert self._proc.stdin is not None
                    self._proc.stdin.write(b"-stay_open\nFalse\n")
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=3)
                except Exception:
                    self._proc.kill()
            self._proc = None

    def read_metadata(self, path: Path) -> dict[str, Any]:
        """Extract key EXIF/QuickTime/GPS/Color metadata as a clean flat-friendly dict."""
        raw = self.execute(["-api", "LargeFileSupport=1", "-j", "-G1", "-n", "-s", str(path)])
        try:
            items = json.loads(raw)
            return items[0] if items else {}
        except json.JSONDecodeError:
            return {}

    def copy_metadata(
        self,
        original: Path,
        converted: Path,
        reset_orientation: bool = False,
        clear_video_rotation: bool = False,
    ) -> None:
        """Copy all EXIF/IPTC/XMP/ICC/QuickTime/Keys/UserData tags + timezone offsets + GPS + mtime."""
        args = [
            "-api",
            "LargeFileSupport=1",
            "-api",
            "QuickTimeUTC=1",
            "-TagsFromFile",
            str(original),
            "-All:All",
            "-EXIF:All",
            "-IPTC:All",
            "-XMP-dc:Description<IPTC:Caption-Abstract",
            "-XMP-dc:Subject<IPTC:Keywords",
            "-XMP-dc:Creator<IPTC:By-line",
            "-XMP:All",
            "-ICC_Profile:All",
            "-QuickTime:All",
            "-Keys:All",
            "-UserData:All",
            "-QuickTime:CreateDate",
            "-QuickTime:ModifyDate",
            "-QuickTime:CreationDate",
            "-Keys:GPSCoordinates",
            "-UserData:GPSCoordinates",
            "-GPSLatitude",
            "-GPSLongitude",
            "-Make",
            "-Model",
        ]
        if clear_video_rotation:
            # FFmpeg bakes Display Matrix rotation into upright pixels; clear source rotation tags to prevent double-rotation
            args.extend(["-Rotation=", "-QuickTime:Rotation=", "-Orientation="])
        args.extend(["-overwrite_original", str(converted)])
        out = self.execute(args)
        out_lower = out.lower()
        has_error = "weren't updated due to errors" in out_lower or (
            "0 image files updated" in out_lower
            and "1 image files unchanged" not in out_lower
            and "1 image files updated" not in out_lower
        )
        if has_error:
            raise RuntimeError(f"ExifTool failed to copy metadata to {converted.name}: {out.strip()}")
        if reset_orientation:
            self.execute(["-Orientation=1", "-n", "-overwrite_original", str(converted)])
        try:
            shutil.copystat(original, converted)
        except OSError:
            pass


def detect_hdr_gain_map_photo(path: Path, exiftool: ExifToolRunner | None = None) -> bool:
    """Detect Apple HDRGainMap / ISO 21496-1 / MPF Ultra HDR gain-map photos."""
    et = exiftool or get_exiftool()
    try:
        meta = et.read_metadata(path)
    except Exception:
        return False
    for k in meta.keys():
        kl = str(k).lower()
        if "hdrgainmap" in kl or "gainmap" in kl or kl.endswith(":mpimage2") or "mpf:" in kl:
            return True
    return False


_EXIFTOOL_SINGLETON = ExifToolRunner()


def get_exiftool() -> ExifToolRunner:
    return _EXIFTOOL_SINGLETON


def extract_creation_datetime(meta: dict[str, Any]) -> tuple[str, str]:
    """Return (raw_timestamp_string, source_tag) prioritizing timezone-aware tags."""
    priority_keys = [
        "QuickTime:CreationDate",
        "Keys:CreationDate",
        "EXIF:DateTimeOriginal",
        "ExifIFD:DateTimeOriginal",
        "XMP:CreateDate",
        "EXIF:CreateDate",
        "QuickTime:CreateDate",
        "Composite:SubSecDateTimeOriginal",
    ]
    for k in priority_keys:
        val = meta.get(k)
        if val and str(val).strip() and not str(val).startswith("0000:00:00"):
            return str(val).strip(), k
    # Fallback suffix search for grouped keys
    for key, val in meta.items():
        if key.endswith((":CreationDate", ":DateTimeOriginal", ":CreateDate")) and val:
            s = str(val).strip()
            if not s.startswith("0000:00:00"):
                return s, key
    return "", ""


def extract_gps(meta: dict[str, Any]) -> tuple[float | None, float | None]:
    """Extract numeric (latitude, longitude) from ExifTool JSON (-n) metadata."""
    lat = None
    lon = None
    for k, v in meta.items():
        if k.endswith(":GPSLatitude") and isinstance(v, (int, float)):
            lat = float(v)
        elif k.endswith(":GPSLongitude") and isinstance(v, (int, float)):
            lon = float(v)
    if lat is not None and lon is not None:
        return lat, lon

    for k, v in meta.items():
        if k.endswith(":GPSCoordinates") and isinstance(v, str):
            nums = re.findall(r"[-+]?\d+\.\d+", v)
            if len(nums) >= 2:
                return float(nums[0]), float(nums[1])
    return None, None


def _parse_exif_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip().replace("Z", "+00:00")
    # Convert "YYYY:MM:DD HH:MM:SS..." date colons to dashes
    m = re.match(r"^(\d{4}):(\d{2}):(\d{2})(.*)$", cleaned)
    if m:
        cleaned = f"{m.group(1)}-{m.group(2)}-{m.group(3)}{m.group(4)}"
    # Strip subseconds if Python < 3.11 edge format or parse via fromisoformat
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        try:
            base = cleaned[:19]
            return datetime.strptime(base, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None


def _first_tag(meta: dict[str, Any], tag_names: tuple[str, ...]) -> str:
    """Return the first non-empty tag value matching any Group0/Group1 suffix (e.g. ':Make')."""
    for name in tag_names:
        for k, v in meta.items():
            if (k == name or k.endswith(f":{name}")) and v is not None and str(v).strip():
                return str(v).strip()
    return ""


def summarize_metadata(meta: dict[str, Any], probe: MediaProbe | None = None) -> dict[str, Any]:
    """Produce a clean UI-friendly metadata summary for Metadata Diff Inspector."""
    dt_raw, dt_tag = extract_creation_datetime(meta)
    lat, lon = extract_gps(meta)
    make = _first_tag(meta, ("Make",))
    model = _first_tag(meta, ("Model",))
    icc = _first_tag(meta, ("ProfileDescription", "ColorSpaceData"))

    out: dict[str, Any] = {
        "creation_date": dt_raw,
        "creation_date_tag": dt_tag,
        "gps_lat": round(lat, 6) if lat is not None else None,
        "gps_lon": round(lon, 6) if lon is not None else None,
        "camera": f"{make} {model}".strip(),
        "color_profile": str(icc).strip(),
    }
    if probe:
        out.update(probe.to_dict())
    return out


def verify_converted_media(
    original_path: Path,
    converted_path: Path,
    media_type: str,
    exiftool: ExifToolRunner | None = None,
    orig_probe: MediaProbe | None = None,
) -> VerificationResult:
    """Verify converted file pixel/stream integrity, creation timestamp (+timezone), GPS, and duration."""
    if not converted_path.exists() or converted_path.stat().st_size == 0:
        return VerificationResult(ok=False, reason="Converted file is missing or empty")

    # 0. Structural / decode verification
    if media_type == "photo":
        try:
            import pillow_heif
            from PIL import Image

            pillow_heif.register_heif_opener()
            with Image.open(converted_path) as im:
                im.load()
                if im.width <= 0 or im.height <= 0:
                    return VerificationResult(ok=False, reason="Converted photo has invalid dimensions")
        except Exception as exc:
            return VerificationResult(ok=False, reason=f"Converted photo failed pixel decode: {exc}")

    et = exiftool or get_exiftool()
    orig_meta = et.read_metadata(original_path)
    new_meta = et.read_metadata(converted_path)

    checks: dict[str, Any] = {}

    # 1. Creation Date & Timezone check
    orig_dt_str, _ = extract_creation_datetime(orig_meta)
    new_dt_str, _ = extract_creation_datetime(new_meta)
    if orig_dt_str:
        orig_dt = _parse_exif_dt(orig_dt_str)
        new_dt = _parse_exif_dt(new_dt_str)
        if orig_dt and new_dt:
            if orig_dt.tzinfo is not None and new_dt.tzinfo is None:
                return VerificationResult(
                    ok=False,
                    reason=f"Timezone offset lost during conversion: original='{orig_dt_str}' vs converted='{new_dt_str}'",
                    checks=checks,
                )
            if orig_dt.tzinfo and new_dt.tzinfo:
                diff = abs((orig_dt - new_dt).total_seconds())
            else:
                diff = abs((orig_dt.replace(tzinfo=None) - new_dt.replace(tzinfo=None)).total_seconds())
            checks["creation_date_diff_sec"] = round(diff, 2)
            if diff > 5.0:
                return VerificationResult(
                    ok=False,
                    reason=f"Creation date mismatch: original='{orig_dt_str}' vs converted='{new_dt_str}'",
                    checks=checks,
                )
        elif not new_dt_str:
            return VerificationResult(
                ok=False,
                reason=f"Creation date lost during conversion (original='{orig_dt_str}')",
                checks=checks,
            )

    # 2. GPS check
    o_lat, o_lon = extract_gps(orig_meta)
    n_lat, n_lon = extract_gps(new_meta)
    if o_lat is not None and o_lon is not None:
        if n_lat is None or n_lon is None:
            return VerificationResult(ok=False, reason="GPS coordinates missing in converted file", checks=checks)
        if abs(o_lat - n_lat) > 0.001 or abs(o_lon - n_lon) > 0.001:
            return VerificationResult(
                ok=False,
                reason=f"GPS mismatch: ({o_lat}, {o_lon}) vs ({n_lat}, {n_lon})",
                checks=checks,
            )
        checks["gps_preserved"] = True

    # 2.5 Camera Make/Model & EXIF OffsetTimeOriginal check
    orig_make = _first_tag(orig_meta, ("Make",))
    orig_model = _first_tag(orig_meta, ("Model",))
    new_make = _first_tag(new_meta, ("Make",))
    new_model = _first_tag(new_meta, ("Model",))
    if orig_make and not new_make:
        return VerificationResult(ok=False, reason=f"Camera Make '{orig_make}' missing in converted file", checks=checks)
    if orig_model and not new_model:
        return VerificationResult(ok=False, reason=f"Camera Model '{orig_model}' missing in converted file", checks=checks)
    if orig_make or orig_model:
        checks["make_model_preserved"] = True

    orig_offset = _first_tag(orig_meta, ("OffsetTimeOriginal",))
    new_offset = _first_tag(new_meta, ("OffsetTimeOriginal",))
    if orig_offset and not new_offset:
        return VerificationResult(
            ok=False,
            reason=f"EXIF OffsetTimeOriginal '{orig_offset}' lost during conversion",
            checks=checks,
        )
    if orig_offset:
        checks["offset_preserved"] = new_offset

    # 3. Video stream & duration check
    if media_type == "video":
        op = orig_probe or probe_media(original_path)
        np = probe_media(converted_path)
        if np.width <= 0 or np.height <= 0 or not np.codec_name:
            return VerificationResult(ok=False, reason="Converted video has invalid or missing video stream", checks=checks)
        op_w = op.display_width or op.width
        op_h = op.display_height or op.height
        np_w = np.display_width or np.width
        np_h = np.display_height or np.height
        if op_w > 0 and op_h > 0 and op_w != op_h and np_w > 0 and np_h > 0 and np_w != np_h:
            if (op_w > op_h) != (np_w > np_h):
                return VerificationResult(
                    ok=False,
                    reason=f"Video orientation mismatch: {op_w}x{op_h} vs {np_w}x{np_h}",
                    checks=checks,
                )
        if op.duration_sec > 0:
            dur_diff = abs(op.duration_sec - np.duration_sec)
            tolerance = max(1.5, op.duration_sec * 0.02)
            checks["duration_diff_sec"] = round(dur_diff, 3)
            if dur_diff > tolerance:
                return VerificationResult(
                    ok=False,
                    reason=f"Video duration mismatch: {op.duration_sec:.2f}s vs {np.duration_sec:.2f}s",
                    checks=checks,
                )

    return VerificationResult(ok=True, reason="Verified", checks=checks)


def convert_photo(
    src_path: Path,
    dst_path: Path,
    opts: PhotoConversionOptions,
    exiftool: ExifToolRunner | None = None,
) -> dict[str, Any]:
    """Convert a photo using macOS native sips (for HEIC/JPEG) or pillow-heif/Pillow/avifenc."""
    caps = _ffmpeg_capabilities()
    et = exiftool or get_exiftool()
    max_dim = get_photo_max_dimension(opts)
    target = opts.target_format.lower()
    engine_used = "pillow"
    pixels_transposed = False

    use_sips = bool(
        caps["is_macos"]
        and caps["sips"]
        and target in ("heic", "jpg")
        and not opts.lossless
        and opts.color_profile == "preserve"
    )

    if use_sips:
        sips_fmt = "heic" if target == "heic" else "jpeg"
        cmd = [
            caps["sips"],
            "-s",
            "format",
            sips_fmt,
            "-s",
            "formatOptions",
            str(opts.quality),
        ]
        if max_dim is not None:
            # sips -Z never upscales? Actually sips -Z WILL upscale if image is smaller, so check dimensions first!
            from PIL import Image

            with Image.open(src_path) as im:
                w, h = im.size
            if max(w, h) > max_dim:
                cmd.extend(["-Z", str(max_dim)])
        cmd.extend([str(src_path), "--out", str(dst_path)])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode == 0 and dst_path.exists() and dst_path.stat().st_size > 0:
            engine_used = "sips (macOS ImageIO)"
        else:
            use_sips = False  # Fall back cleanly to pillow-heif/Pillow

    if not use_sips:
        import pillow_heif
        from PIL import Image, ImageOps

        pillow_heif.register_heif_opener()

        with Image.open(src_path) as img:
            icc_profile = img.info.get("icc_profile") if opts.color_profile == "preserve" else None
            # Apply EXIF orientation to pixels if resizing or saving via Pillow
            transposed = ImageOps.exif_transpose(img)
            pixels_transposed = transposed is not img
            work = transposed

            if max_dim is not None and max(work.size) > max_dim:
                work.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

            if target == "jpg":
                if work.mode not in ("RGB", "L"):
                    work = work.convert("RGB")
                save_kwargs: dict[str, Any] = {"quality": opts.quality, "optimize": True}
                if icc_profile:
                    save_kwargs["icc_profile"] = icc_profile
                work.save(dst_path, format="JPEG", **save_kwargs)
                engine_used = "pillow"
            elif target == "heic":
                if work.mode == "P":
                    work = work.convert("RGBA")
                save_kwargs = {"quality": opts.quality}
                if icc_profile:
                    save_kwargs["icc_profile"] = icc_profile
                work.save(dst_path, format="HEIF", **save_kwargs)
                engine_used = "pillow-heif"
            elif target == "webp":
                save_kwargs = {"quality": opts.quality, "lossless": opts.lossless, "method": 4}
                if icc_profile:
                    save_kwargs["icc_profile"] = icc_profile
                work.save(dst_path, format="WEBP", **save_kwargs)
                engine_used = "pillow-webp"
            elif target == "avif":
                if caps["avifenc"] and src_path.suffix.lower() in (".png", ".jpg", ".jpeg") and max_dim is None:
                    cmd = [caps["avifenc"], "--min", "0", "--max", "63", "-q", str(opts.quality)]
                    if opts.lossless:
                        cmd.append("--lossless")
                    cmd.extend([str(src_path), str(dst_path)])
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                    if res.returncode == 0 and dst_path.exists():
                        engine_used = "avifenc"
                    else:
                        save_kwargs = {"quality": opts.quality}
                        if icc_profile:
                            save_kwargs["icc_profile"] = icc_profile
                        work.save(dst_path, format="AVIF", **save_kwargs)
                        engine_used = "pillow-avif"
                else:
                    save_kwargs = {"quality": opts.quality}
                    if icc_profile:
                        save_kwargs["icc_profile"] = icc_profile
                    work.save(dst_path, format="AVIF", **save_kwargs)
                    engine_used = "pillow-avif"

    et.copy_metadata(src_path, dst_path, reset_orientation=pixels_transposed)
    return {"engine": engine_used}


def resolve_video_encoder(opts: VideoConversionOptions) -> str:
    """Resolve concrete ffmpeg video encoder with automatic platform fallback."""
    caps = _ffmpeg_capabilities()
    codec = opts.target_codec
    want_vt = opts.encoder_engine == "videotoolbox" and caps["is_macos"]

    if codec == "h265":
        if want_vt and caps["hevc_videotoolbox"]:
            return "hevc_videotoolbox"
        return "libx265"
    if codec == "h264":
        if want_vt and caps["h264_videotoolbox"]:
            return "h264_videotoolbox"
        return "libx264"
    # AV1 uses libsvtav1 (VideoToolbox does not encode AV1)
    return "libsvtav1"


def build_video_ffmpeg_command(
    src_path: Path,
    dst_path: Path,
    probe: MediaProbe,
    opts: VideoConversionOptions,
    force_aac_audio: bool = False,
) -> tuple[list[str], str]:
    """Construct an optimized ffmpeg command preserving HDR/orientation and metadata."""
    caps = _ffmpeg_capabilities()
    ffmpeg_bin = caps["ffmpeg"] or "ffmpeg"
    encoder = resolve_video_encoder(opts)

    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-i", str(src_path)]

    # Build video filters (scaling + optional FPS cap + optional HDR->SDR tonemap)
    vfilters: list[str] = []
    max_h = get_video_max_height(opts)
    disp_w = probe.display_width or probe.width
    disp_h = probe.display_height or probe.height
    if max_h is not None and disp_w > 0 and disp_h > 0:
        short_side = min(disp_w, disp_h)
        if short_side > max_h:
            # Preserve portrait vs landscape aspect ratio cleanly with even dimensions
            if disp_h > disp_w:
                vfilters.append(f"scale={max_h}:-2:flags=lanczos")
            else:
                vfilters.append(f"scale=-2:{max_h}:flags=lanczos")

    fps_capped = bool(opts.max_fps is not None and probe.fps > (opts.max_fps + 0.5))
    if fps_capped:
        vfilters.append(f"fps={opts.max_fps}")

    preserve_hdr = probe.is_hdr and opts.hdr_mode == "preserve_10bit" and encoder != "h264_videotoolbox" and encoder != "libx264"
    if probe.is_hdr and opts.hdr_mode == "tonemap_sdr":
        if caps["has_zscale"] and caps["has_tonemap"]:
            vfilters.append(
                "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
            )
        elif caps["has_colorspace"]:
            vfilters.append("colorspace=all=bt709:iall=bt2020:fast=1,format=yuv420p")
        else:
            vfilters.append("format=yuv420p")

    if vfilters:
        cmd.extend(["-vf", ",".join(vfilters)])

    cmd.extend(["-fps_mode", "cfr" if fps_capped else "passthrough"])
    cmd.extend(["-c:v", encoder])

    # Encoder-specific quality, pixel format, and HDR flags
    if encoder in ("hevc_videotoolbox", "h264_videotoolbox"):
        if caps["is_apple_silicon"]:
            cmd.extend(["-q:v", str(opts.vt_quality)])
        else:
            cmd.extend(["-b:v", opts.vt_bitrate_fallback])

        if encoder == "hevc_videotoolbox":
            cmd.extend(["-tag:v", "hvc1"])
            if preserve_hdr:
                cmd.extend(["-profile:v", "main10", "-pix_fmt", "p010le"])
            else:
                cmd.extend(["-pix_fmt", "yuv420p"])
        else:
            cmd.extend(["-pix_fmt", "yuv420p"])
    elif encoder == "libx265":
        cmd.extend(["-crf", str(opts.crf), "-preset", opts.software_preset, "-tag:v", "hvc1"])
        if preserve_hdr:
            cmd.extend(["-pix_fmt", "yuv420p10le"])
        else:
            cmd.extend(["-pix_fmt", "yuv420p"])
    elif encoder == "libsvtav1":
        preset_map = {"fast": "8", "medium": "6", "slow": "4"}
        cmd.extend(["-crf", str(opts.crf), "-preset", preset_map.get(opts.software_preset, "6")])
        if preserve_hdr:
            cmd.extend(["-pix_fmt", "yuv420p10le"])
        else:
            cmd.extend(["-pix_fmt", "yuv420p"])
    elif encoder == "libx264":
        cmd.extend(["-crf", str(opts.crf), "-preset", opts.software_preset, "-pix_fmt", "yuv420p"])

    # Color metadata flags
    if preserve_hdr:
        primaries = probe.color_primaries or "bt2020"
        trc = probe.color_transfer or "arib-std-b67"
        space = probe.color_space or "bt2020_ncl"
        cmd.extend(["-color_primaries", primaries, "-color_trc", trc, "-colorspace", space])
    elif probe.is_hdr and opts.hdr_mode == "tonemap_sdr":
        cmd.extend(["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"])

    if opts.max_bitrate_mbps is not None:
        max_rate = f"{opts.max_bitrate_mbps}M"
        buf_size = f"{opts.max_bitrate_mbps * 2}M"
        cmd.extend(["-maxrate", max_rate, "-bufsize", buf_size])
    elif encoder in ("hevc_videotoolbox", "h264_videotoolbox") and probe.bitrate_bps > 0:
        # Soft 85% ceiling prevents noisy low-light clips from ballooning larger than original
        soft_cap_bps = max(500_000, int(probe.bitrate_bps * 0.85))
        cmd.extend(["-maxrate", str(soft_cap_bps), "-bufsize", str(soft_cap_bps * 2)])

    # Audio settings
    audio_mode = "aac_192" if force_aac_audio else opts.audio_mode
    if audio_mode == "copy" and not opts.stereo_downmix:
        cmd.extend(["-c:a", "copy"])
    elif audio_mode.startswith("opus"):
        bitrate = "96k" if audio_mode == "opus_96" else "128k"
        cmd.extend(["-c:a", "libopus", "-b:a", bitrate])
    else:
        bitrate_map = {"aac_128": "128k", "aac_192": "192k", "aac_256": "256k"}
        cmd.extend(["-c:a", "aac", "-b:a", bitrate_map.get(audio_mode, "192k")])

    if fps_capped and audio_mode != "copy":
        cmd.extend(["-af", "aresample=async=1000:first_pts=0"])

    if opts.stereo_downmix and audio_mode != "copy":
        cmd.extend(["-ac", "2"])

    # Container & metadata preservation flags
    cmd.extend(["-map_metadata", "0"])
    if opts.target_container in ("mp4", "mov"):
        cmd.extend(["-movflags", "use_metadata_tags+faststart"])

    cmd.extend(["-progress", "pipe:1", "-nostats", str(dst_path)])
    return cmd, encoder


def convert_video(
    src_path: Path,
    dst_path: Path,
    opts: VideoConversionOptions,
    probe: MediaProbe | None = None,
    exiftool: ExifToolRunner | None = None,
    on_progress: Callable[[float, float], None] | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Transcode a video with live progress/FPS reporting, audio fallback, and ExifTool metadata copy."""
    src_probe = probe or probe_media(src_path)
    et = exiftool or get_exiftool()

    def _run_ffmpeg(force_aac: bool) -> tuple[int, str, str, float]:
        cmd, encoder_used = build_video_ffmpeg_command(src_path, dst_path, src_probe, opts, force_aac_audio=force_aac)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        last_fps = 0.0
        start_ts = time.monotonic()
        assert proc.stdout is not None
        for line in proc.stdout:
            if should_abort and should_abort():
                proc.terminate()
                proc.wait(timeout=5)
                raise InterruptedError("Video conversion cancelled by user")
            line = line.strip()
            if line.startswith("fps="):
                try:
                    last_fps = float(line.split("=", 1)[1])
                except ValueError:
                    pass
            elif line.startswith("out_time_us=") and src_probe.duration_sec > 0:
                try:
                    us = int(line.split("=", 1)[1])
                    pct = min(99.0, max(0.0, (us / 1_000_000.0) / src_probe.duration_sec * 100.0))
                    if on_progress:
                        on_progress(pct, last_fps)
                except ValueError:
                    pass
        stderr_out = proc.stderr.read() if proc.stderr else ""
        rc = proc.wait()
        elapsed = max(0.01, time.monotonic() - start_ts)
        if last_fps == 0.0 and src_probe.duration_sec > 0 and src_probe.fps > 0:
            last_fps = (src_probe.duration_sec * src_probe.fps) / elapsed
        return rc, stderr_out, encoder_used, last_fps

    rc, err, encoder_used, avg_fps = _run_ffmpeg(force_aac=False)
    if rc != 0 and opts.audio_mode == "copy":
        # Audio stream incompatible with target container -> auto-fallback to AAC 192k
        dst_path.unlink(missing_ok=True)
        rc, err, encoder_used, avg_fps = _run_ffmpeg(force_aac=True)

    if rc != 0 or not dst_path.exists() or dst_path.stat().st_size == 0:
        raise RuntimeError(f"ffmpeg ({encoder_used}) failed (exit {rc}): {err[-500:]}")

    if on_progress:
        on_progress(100.0, avg_fps)

    et.copy_metadata(src_path, dst_path, reset_orientation=False, clear_video_rotation=True)
    return {
        "encoder": encoder_used,
        "encoding_fps": round(avg_fps, 1),
        "hdr_preserved": src_probe.is_hdr and opts.hdr_mode == "preserve_10bit",
    }


def evaluate_profile_skip_reason(
    filename: str,
    media_type: str,
    profile: ConversionProfile,
) -> str | None:
    """Return a human-readable skip reason if the file is already in target format/suffix/policy."""
    ext = Path(filename).suffix.lower()
    if media_type == "photo":
        if not profile.photo.enabled:
            return "Photo conversion disabled in profile"
        if ext in {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".orf"}:
            if profile.photo.raw_policy == "skip":
                return f"RAW policy skips {ext}"
            return None
        target_exts = {".heic", ".heif"} if profile.photo.target_format == "heic" else {f".{profile.photo.target_format}"}
        if profile.photo.target_format == "jpg":
            target_exts = {".jpg", ".jpeg"}
        if ext in target_exts:
            return f"Already in target format ({ext})"
        allowed = {s.lower() for s in profile.photo.source_formats}
        if allowed and ext not in allowed:
            return f"Source format {ext} not selected in profile filters"
        return None

    # Video
    if not profile.video.enabled:
        return "Video conversion disabled in profile"
    from backend.config import video_already_has_target_suffix

    if video_already_has_target_suffix(filename, profile.video):
        return "Already contains target/optimized video suffix (e.g. _h265)"
    return None


def should_skip_video_smart(probe: MediaProbe, opts: VideoConversionOptions) -> str | None:
    """Optional smart pre-skip based on slow-mo FPS, target codec, resolution, and bitrate."""
    if opts.skip_high_fps_slowmo and probe.fps >= opts.slowmo_fps_threshold:
        return (
            f"Skipped (high-FPS slow-mo {probe.fps:.1f}fps >= {opts.slowmo_fps_threshold:.0f}fps"
            " — preserves Apple slow-mo metadata)"
        )
    if not opts.skip_if_already_target_codec:
        return None
    codec_map = {"h265": {"hevc", "h265"}, "av1": {"av1"}, "h264": {"h264", "avc1"}}
    expected = codec_map.get(opts.target_codec, set())
    if probe.codec_name.lower() not in expected:
        return None

    max_h = get_video_max_height(opts)
    disp_w = probe.display_width or probe.width
    disp_h = probe.display_height or probe.height
    short_side = min(disp_w, disp_h) if (disp_w and disp_h) else 0
    if max_h is not None and short_side > max_h:
        return None

    if opts.skip_if_max_bitrate_mbps is not None and probe.duration_sec > 0 and probe.size_bytes > 0:
        mbps = (probe.size_bytes * 8.0) / (probe.duration_sec * 1_000_000.0)
        if mbps > opts.skip_if_max_bitrate_mbps:
            return None

    return f"Smart skip: already {probe.codec_name} within target resolution/bitrate"


def should_skip_bitrate_pre_download(
    codec_name: str,
    width: int,
    height: int,
    size_bytes: int,
    duration_sec: float,
    fps: float,
    opts: VideoConversionOptions,
) -> str | None:
    """Pre-download smart skip check using asset metadata or cached probe info (avoids multi-GB downloads)."""
    if opts.skip_high_fps_slowmo and fps >= opts.slowmo_fps_threshold:
        return (
            f"Pre-skipped (high-FPS slow-mo {fps:.1f}fps >= {opts.slowmo_fps_threshold:.0f}fps"
            " — preserves Apple slow-mo metadata)"
        )
    if not opts.skip_if_already_target_codec or not codec_name:
        return None
    codec_map = {"h265": {"hevc", "h265"}, "av1": {"av1"}, "h264": {"h264", "avc1"}}
    if codec_name.lower() not in codec_map.get(opts.target_codec, set()):
        return None
    max_h = get_video_max_height(opts)
    short_side = min(width, height) if (width and height) else 0
    if max_h is not None and short_side > max_h:
        return None
    if opts.skip_if_max_bitrate_mbps is not None and duration_sec > 0 and size_bytes > 0:
        mbps = (size_bytes * 8.0) / (duration_sec * 1_000_000.0)
        if mbps > opts.skip_if_max_bitrate_mbps:
            return None
    if width > 0 and height > 0:
        return f"Pre-skipped before download: already {codec_name} within target resolution/bitrate"
    return None


def generate_visual_comparison(
    src_path: Path,
    dst_path: Path,
    media_type: str,
    work_dir: Path,
    orig_probe: MediaProbe | None = None,
) -> dict[str, Any]:
    """Generate browser-safe before/after PNG previews + SSIM/PSNR quality metrics inside work_dir."""
    import base64

    caps = _ffmpeg_capabilities()
    ffmpeg_bin = caps["ffmpeg"] or "ffmpeg"
    orig_img = work_dir / "before_preview.png"
    new_img = work_dir / "after_preview.png"

    ssim_score: float | None = None
    psnr_db: float | None = None

    if media_type == "photo":
        import pillow_heif
        from PIL import Image, ImageOps

        pillow_heif.register_heif_opener()
        for p_in, p_out in ((src_path, orig_img), (dst_path, new_img)):
            with Image.open(p_in) as im:
                rgb = ImageOps.exif_transpose(im).convert("RGB")
                rgb.thumbnail((960, 960), Image.Resampling.LANCZOS)
                rgb.save(p_out, format="PNG")
        # Ensure identical dimensions for ffmpeg SSIM/PSNR comparison
        with Image.open(orig_img) as a, Image.open(new_img) as b:
            if a.size != b.size:
                b.resize(a.size, Image.Resampling.LANCZOS).save(new_img, format="PNG")
    else:
        op = orig_probe or probe_media(src_path)
        seek_sec = max(0.0, op.duration_sec * 0.5) if op.duration_sec > 0.5 else 0.0
        for p_in, p_out in ((src_path, orig_img), (dst_path, new_img)):
            vf = "scale=960:-2:flags=lanczos,format=rgb24"
            cmd = [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-ss",
                f"{seek_sec:.2f}",
                "-i",
                str(p_in),
                "-frames:v",
                "1",
                "-vf",
                vf,
                str(p_out),
            ]
            subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True)

    # Compute SSIM & PSNR via ffmpeg
    try:
        cmp_cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-i",
            str(orig_img),
            "-i",
            str(new_img),
            "-lavfi",
            "[1:v][0:v]scale2ref[dist][ref];[dist][ref]ssim;[dist][ref]psnr",
            "-f",
            "null",
            "-",
        ]
        res = subprocess.run(cmp_cmd, capture_output=True, text=True, timeout=30)
        combined = (res.stderr or "") + "\n" + (res.stdout or "")
        m_ssim = re.search(r"All:([0-9.]+)", combined)
        m_psnr = re.search(r"average:([0-9.]+|inf)", combined)
        if m_ssim:
            ssim_score = round(float(m_ssim.group(1)), 4)
        if m_psnr:
            psnr_db = 99.9 if m_psnr.group(1) == "inf" else round(float(m_psnr.group(1)), 2)
    except Exception:
        pass

    before_b64 = base64.b64encode(orig_img.read_bytes()).decode("ascii") if orig_img.exists() else ""
    after_b64 = base64.b64encode(new_img.read_bytes()).decode("ascii") if new_img.exists() else ""

    orig_size = src_path.stat().st_size
    new_size = dst_path.stat().st_size
    savings_pct = ((orig_size - new_size) / orig_size * 100.0) if orig_size > 0 else 0.0

    return {
        "before_data_url": f"data:image/png;base64,{before_b64}" if before_b64 else "",
        "after_data_url": f"data:image/png;base64,{after_b64}" if after_b64 else "",
        "ssim": ssim_score,
        "psnr_db": psnr_db,
        "original_size": orig_size,
        "new_size": new_size,
        "savings_pct": round(savings_pct, 2),
    }


def benchmark_video_sample(
    src_path: Path,
    profiles: list[ConversionProfile],
    work_dir: Path,
    orig_probe: MediaProbe | None = None,
) -> dict[str, Any]:
    """Extract a 10-second middle clip and benchmark up to 2 profiles with SSIM/PSNR & projected savings."""
    caps = _ffmpeg_capabilities()
    ffmpeg_bin = caps["ffmpeg"] or "ffmpeg"
    op = orig_probe or probe_media(src_path)
    clip_dur = min(10.0, op.duration_sec) if op.duration_sec > 0 else 10.0
    start_sec = max(0.0, (op.duration_sec - clip_dur) / 2.0) if op.duration_sec > clip_dur else 0.0

    sample_src = work_dir / f"sample_10s{src_path.suffix or '.mov'}"
    clip_cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-ss",
        f"{start_sec:.2f}",
        "-i",
        str(src_path),
        "-t",
        f"{clip_dur:.2f}",
        "-c",
        "copy",
        str(sample_src),
    ]
    res = subprocess.run(clip_cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0 or not sample_src.exists() or sample_src.stat().st_size == 0:
        sample_src = src_path

    sample_probe = probe_media(sample_src)
    sample_orig_size = sample_src.stat().st_size
    full_orig_size = src_path.stat().st_size

    results: list[dict[str, Any]] = []
    for idx, prof in enumerate(profiles[:2]):
        out_ext = f".{prof.video.target_container}"
        dst_clip = work_dir / f"bench_{idx}_{prof.id}{out_ext}"
        t0 = time.monotonic()
        enc_meta = convert_video(sample_src, dst_clip, prof.video, probe=sample_probe)
        elapsed = max(0.01, time.monotonic() - t0)
        vis_dir = work_dir / f"vis_{idx}"
        vis_dir.mkdir(parents=True, exist_ok=True)
        vis = generate_visual_comparison(sample_src, dst_clip, "video", vis_dir, orig_probe=sample_probe)
        ratio = (dst_clip.stat().st_size / sample_orig_size) if sample_orig_size > 0 else 1.0
        proj_new_size = int(full_orig_size * ratio)
        results.append(
            {
                "profile_id": prof.id,
                "profile_name": prof.name,
                "encoder": enc_meta.get("encoder", ""),
                "encoding_fps": enc_meta.get("encoding_fps", 0.0),
                "elapsed_sec": round(elapsed, 2),
                "sample_orig_size": sample_orig_size,
                "sample_new_size": dst_clip.stat().st_size,
                "projected_new_size": proj_new_size,
                "projected_savings_pct": round((1.0 - ratio) * 100.0, 2),
                "ssim": vis.get("ssim"),
                "psnr_db": vis.get("psnr_db"),
                "before_data_url": vis.get("before_data_url", ""),
                "after_data_url": vis.get("after_data_url", ""),
            }
        )

    return {
        "clip_start_sec": round(start_sec, 2),
        "clip_duration_sec": round(sample_probe.duration_sec or clip_dur, 2),
        "original_size": full_orig_size,
        "hdr_format": op.hdr_format,
        "results": results,
    }
