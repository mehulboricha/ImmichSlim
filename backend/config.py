"""Configuration, conversion profiles, filename builders, and secret masking."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
import uuid
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "data" / "config.yaml"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "immichslim.db"
DEFAULT_TEMP_DIR = PROJECT_ROOT / ".temp"

RAW_EXTENSIONS = {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".orf"}
PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".webp", ".heic", ".heif", ".avif"}
VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".3gp", ".webm"}

MASK_PREFIX = "••••"


def _mask_secret(val: str) -> str:
    if not val:
        return ""
    if val.startswith(MASK_PREFIX):
        return val
    if len(val) <= 4:
        return MASK_PREFIX
    return f"{MASK_PREFIX}{val[-4:]}"


def _is_masked(val: str) -> bool:
    return bool(val) and val.startswith(MASK_PREFIX)


class PhotoConversionOptions(BaseModel):
    enabled: bool = True
    target_format: Literal["heic", "avif", "webp", "jpg"] = "heic"
    quality: int = Field(default=85, ge=1, le=100)
    lossless: bool = False
    max_resolution: Literal["original", "4k", "12mp", "2560", "1080p", "custom"] = "original"
    custom_max_px: int = Field(default=3840, ge=320, le=16000)
    source_formats: list[str] = Field(
        default_factory=lambda: [".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif"]
    )
    raw_policy: Literal["skip", "convert"] = "skip"
    color_profile: Literal["preserve", "srgb"] = "preserve"
    filename_suffix: str = ""
    skip_hdr_gain_map_photos: bool = False


class VideoConversionOptions(BaseModel):
    enabled: bool = True
    target_codec: Literal["h265", "av1", "h264"] = "h265"
    target_container: Literal["mp4", "mkv", "mov"] = "mp4"
    encoder_engine: Literal["videotoolbox", "software"] = "videotoolbox"
    vt_quality: int = Field(default=65, ge=1, le=100)
    vt_bitrate_fallback: str = "8M"
    crf: int = Field(default=22, ge=0, le=63)
    software_preset: Literal["fast", "medium", "slow"] = "medium"
    max_bitrate_mbps: float | None = Field(default=None, ge=0.5, le=200.0)
    max_resolution: Literal["1080p", "original", "4k", "1440p", "720p", "custom"] = "1080p"
    custom_max_height: int = Field(default=1080, ge=240, le=4320)
    max_fps: int | None = Field(default=None, ge=15, le=120)
    hdr_mode: Literal["preserve_10bit", "tonemap_sdr"] = "preserve_10bit"
    audio_mode: Literal["copy", "aac_128", "aac_192", "aac_256", "opus_96", "opus_128"] = "copy"
    stereo_downmix: bool = False
    suffix_mode: Literal["codec_dynamic", "custom", "none"] = "codec_dynamic"
    custom_suffix: str = "_opt"
    skip_optimized_suffixes: list[str] = Field(
        default_factory=lambda: ["_h265", "_av1", "_h264", "_hevc"]
    )
    skip_if_already_target_codec: bool = True
    skip_if_max_bitrate_mbps: float | None = Field(default=None, ge=0.5, le=200.0)
    skip_high_fps_slowmo: bool = True
    slowmo_fps_threshold: float = Field(default=65.0, ge=30.0, le=240.0)


class LivePhotoOptions(BaseModel):
    policy: Literal["keep", "strip", "compress_mov"] = "keep"
    age_mode: Literal["same_as_global", "immediate", "custom_days"] = "same_as_global"
    custom_age_days: int = Field(default=30, ge=0, le=36500)
    external_max_duration_sec: float = Field(default=5.0, ge=2.0, le=15.0)
    paired_still_extensions: list[str] = Field(
        default_factory=lambda: [".heic", ".heif", ".jpg", ".jpeg"]
    )
    include_android_motion_photos: bool = True
    strip_confirmed: bool = False


class ConversionProfile(BaseModel):
    id: str
    name: str
    description: str = ""
    builtin: bool = False
    conversion_age_days: int | None = Field(default=None, ge=0, le=36500)
    photo: PhotoConversionOptions = Field(default_factory=PhotoConversionOptions)
    video: VideoConversionOptions = Field(default_factory=VideoConversionOptions)
    live_photo: LivePhotoOptions = Field(default_factory=LivePhotoOptions)


def compute_action_settings_signature(
    action_type: str,
    profile: ConversionProfile,
    min_savings_percent: float = 0.0,
) -> str:
    """Stable short hash of effective conversion options for skip-tracking."""
    if action_type == "photo_convert":
        payload: dict[str, Any] = {
            "action": action_type,
            "photo": profile.photo.model_dump(mode="json"),
            "min_savings_percent": round(float(min_savings_percent), 4),
        }
    elif action_type == "video_convert":
        payload = {
            "action": action_type,
            "video": profile.video.model_dump(mode="json"),
            "min_savings_percent": round(float(min_savings_percent), 4),
        }
    else:
        payload = {
            "action": action_type,
            "live_photo": profile.live_photo.model_dump(mode="json"),
        }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def get_builtin_profiles() -> list[ConversionProfile]:
    """Return the 4 flagship built-in conversion profiles."""
    return [
        ConversionProfile(
            id="immichslim_default",
            name="ImmichSlim Default",
            description="Photos -> .heic (Q85, original res) | Videos -> 1080p H.265 .mp4 (VideoToolbox, Q65, 10-bit HDR, copy audio, _h265) | Live Photos -> Keep",
            builtin=True,
            photo=PhotoConversionOptions(
                enabled=True,
                target_format="heic",
                quality=85,
                max_resolution="original",
            ),
            video=VideoConversionOptions(
                enabled=True,
                target_codec="h265",
                target_container="mp4",
                encoder_engine="videotoolbox",
                vt_quality=65,
                max_resolution="1080p",
                hdr_mode="preserve_10bit",
                audio_mode="copy",
                suffix_mode="codec_dynamic",
            ),
            live_photo=LivePhotoOptions(policy="keep"),
        ),
        ConversionProfile(
            id="4k_archival",
            name="4K Archival",
            description="Photos -> .heic (Q90, original res) | Videos -> Original Res H.265 .mp4 (10-bit HDR, copy audio, _h265) | Live Photos -> Keep",
            builtin=True,
            photo=PhotoConversionOptions(
                enabled=True,
                target_format="heic",
                quality=90,
                max_resolution="original",
            ),
            video=VideoConversionOptions(
                enabled=True,
                target_codec="h265",
                target_container="mp4",
                encoder_engine="videotoolbox",
                vt_quality=72,
                crf=19,
                max_resolution="original",
                hdr_mode="preserve_10bit",
                audio_mode="copy",
                suffix_mode="codec_dynamic",
            ),
            live_photo=LivePhotoOptions(policy="keep"),
        ),
        ConversionProfile(
            id="max_space_saver",
            name="Max Space Saver",
            description="Photos -> .avif (Q75, max 4032px) | Videos -> 1080p AV1 (libsvtav1, 30fps cap, Opus 128k, _av1) | Live Photos -> Strip .MOV",
            builtin=True,
            photo=PhotoConversionOptions(
                enabled=True,
                target_format="avif",
                quality=75,
                max_resolution="12mp",
            ),
            video=VideoConversionOptions(
                enabled=True,
                target_codec="av1",
                target_container="mp4",
                encoder_engine="software",
                crf=30,
                software_preset="medium",
                max_resolution="1080p",
                max_fps=30,
                hdr_mode="preserve_10bit",
                audio_mode="opus_128",
                suffix_mode="codec_dynamic",
            ),
            live_photo=LivePhotoOptions(policy="strip"),
        ),
        ConversionProfile(
            id="universal_compatibility",
            name="Universal Compatibility",
            description="Photos -> .jpg (Q88) | Videos -> 1080p H.264 .mp4 (SDR tone-mapped, AAC 192k, _h264) | Live Photos -> Keep",
            builtin=True,
            photo=PhotoConversionOptions(
                enabled=True,
                target_format="jpg",
                quality=88,
                max_resolution="original",
                source_formats=[".heic", ".heif", ".png", ".bmp", ".tiff", ".tif", ".webp", ".avif"],
                color_profile="srgb",
            ),
            video=VideoConversionOptions(
                enabled=True,
                target_codec="h264",
                target_container="mp4",
                encoder_engine="videotoolbox",
                vt_quality=68,
                crf=20,
                max_resolution="1080p",
                hdr_mode="tonemap_sdr",
                audio_mode="aac_192",
                suffix_mode="codec_dynamic",
            ),
            live_photo=LivePhotoOptions(policy="keep"),
        ),
    ]


class PerformanceConfig(BaseModel):
    photo_workers: int = Field(default=4, ge=1, le=16)
    video_workers: int = Field(default=2, ge=1, le=8)
    min_savings_percent: float = Field(default=0.0, ge=0.0, le=95.0)
    global_age_days: int = Field(default=365, ge=0, le=36500)
    prevent_mac_sleep: bool = True
    pause_on_low_battery: bool = False
    min_battery_percent: int = Field(default=25, ge=5, le=95)
    skip_edited_assets: bool = True
    skip_manual_faces: bool = False
    min_temp_free_gb: float = Field(default=2.0, ge=0.5, le=100.0)


class LoadGuardConfig(BaseModel):
    enabled: bool = True
    method: Literal["http", "ssh"] = "http"
    http_url: str = "http://YOUR_SERVER_IP:9095/load"
    ssh_host: str = ""
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = ""
    ssh_key_path: str = "~/.ssh/id_ed25519"
    ssh_password: str = ""
    max_load_threshold: float = Field(default=8.0, ge=0.5, le=128.0)
    poll_interval_sec: int = Field(default=10, ge=2, le=300)
    check_immich_jobs: bool = False
    max_immich_queued_jobs: int = Field(default=50, ge=1, le=5000)


class ImmichUserConfig(BaseModel):
    id: str = Field(default_factory=lambda: f"user-{uuid.uuid4().hex[:8]}")
    name: str
    user_type: Literal["admin", "standard"] = "standard"
    api_key: str = ""
    enabled: bool = True
    server_url: str = ""
    instance_id: str = ""
    instance_name: str = ""
    is_admin: bool | None = None


def _resolve_effective_profile(
    cfg: RootConfig,
    active_profile_id: str,
    profile_override: ConversionProfile | None,
    profile_id_override: str | None = None,
) -> ConversionProfile:
    if profile_id_override and profile_id_override != "__instance__":
        if profile_override and profile_id_override == profile_override.id:
            return profile_override
        return cfg.get_profile(profile_id_override)
    if profile_override is not None:
        return profile_override
    return cfg.get_profile(active_profile_id)


class ImmichInstanceConfig(BaseModel):
    id: str = Field(default_factory=lambda: f"inst-{uuid.uuid4().hex[:8]}")
    name: str = "Primary Immich"
    server_url: str = "http://YOUR_IMMICH_SERVER:2283"
    enabled: bool = True
    active_profile_id: str = "immichslim_default"
    profile_override: ConversionProfile | None = None
    load_guard: LoadGuardConfig = Field(default_factory=LoadGuardConfig)
    users: list[ImmichUserConfig] = Field(default_factory=list)

    def get_effective_profile(
        self,
        cfg: RootConfig,
        profile_id_override: str | None = None,
    ) -> ConversionProfile:
        return _resolve_effective_profile(
            cfg, self.active_profile_id, self.profile_override, profile_id_override
        )


class ExternalSourceConfig(BaseModel):
    id: str = Field(default_factory=lambda: f"ext-{uuid.uuid4().hex[:8]}")
    name: str
    source_type: Literal["volume", "smb"] = "volume"
    volume_path: str = ""
    smb_host: str = ""
    smb_port: int = 445
    smb_share: str = ""
    smb_username: str = ""
    smb_password: str = ""
    smb_base_path: str = ""
    exclusions: list[str] = Field(
        default_factory=lambda: ["immich_data", "@eaDir", ".Trash", "_ImmichSlim_Trash", "#recycle"]
    )
    trash_mode: Literal["mirror_trash", "direct_delete"] = "mirror_trash"
    immich_instance_id: str = ""
    immich_library_id: str = ""
    trigger_immich_scan: bool = False
    immich_admin_url: str = ""
    immich_admin_api_key: str = ""
    active_profile_id: str = "immichslim_default"
    profile_override: ConversionProfile | None = None
    load_guard: LoadGuardConfig = Field(default_factory=LoadGuardConfig)
    enabled: bool = True

    def get_effective_profile(
        self,
        cfg: RootConfig,
        profile_id_override: str | None = None,
    ) -> ConversionProfile:
        if self.immich_instance_id:
            inst = cfg.get_instance(self.immich_instance_id)
            if inst:
                return inst.get_effective_profile(cfg, profile_id_override)
        return _resolve_effective_profile(
            cfg, self.active_profile_id, self.profile_override, profile_id_override
        )


class NotificationConfig(BaseModel):
    webhook_enabled: bool = False
    webhook_url: str = ""
    notify_on_complete: bool = True
    notify_on_error: bool = True


class AuthConfig(BaseModel):
    enabled: bool = True
    username: str = "ImmichSlim"
    password_hash: str = ""
    session_secret: str = ""
    session_ttl_hours: int = Field(default=168, ge=1, le=8760)
    is_default_password: bool = True


class AppSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    dry_run: bool = True
    active_profile_id: str = "immichslim_default"
    temp_dir: str = str(DEFAULT_TEMP_DIR)
    db_path: str = str(DEFAULT_DB_PATH)


class RootConfig(BaseModel):
    app: AppSettings = Field(default_factory=AppSettings)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    performance: PerformanceConfig = Field(default_factory=PerformanceConfig)
    load_guard: LoadGuardConfig = Field(default_factory=LoadGuardConfig)
    immich_instances: list[ImmichInstanceConfig] = Field(default_factory=list)
    external_sources: list[ExternalSourceConfig] = Field(default_factory=list)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
    custom_profiles: list[ConversionProfile] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_users(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        legacy_users = out.pop("immich_users", None)
        if legacy_users and not out.get("immich_instances"):
            grouped: dict[str, dict[str, Any]] = {}
            legacy_lg = out.get("load_guard")
            first_inst = True
            for raw_u in legacy_users:
                if hasattr(raw_u, "model_dump"):
                    u_dict = raw_u.model_dump()
                elif isinstance(raw_u, dict):
                    u_dict = dict(raw_u)
                else:
                    continue
                url = str(u_dict.get("server_url") or "http://YOUR_IMMICH_SERVER:2283").strip().rstrip("/")
                key = url.lower()
                if key not in grouped:
                    inst_idx = len(grouped) + 1
                    inst_name = "Primary Immich" if inst_idx == 1 else f"Immich Instance {inst_idx}"
                    lg_dict = (
                        (legacy_lg.model_dump() if hasattr(legacy_lg, "model_dump") else dict(legacy_lg))
                        if (first_inst and legacy_lg)
                        else LoadGuardConfig().model_dump()
                    )
                    first_inst = False
                    grouped[key] = {
                        "id": f"inst-{uuid.uuid4().hex[:8]}",
                        "name": inst_name,
                        "server_url": url,
                        "enabled": True,
                        "load_guard": lg_dict,
                        "users": [],
                    }
                if "user_type" not in u_dict:
                    u_dict["user_type"] = "admin" if u_dict.get("is_admin") is True else "standard"
                grouped[key]["users"].append(u_dict)
            out["immich_instances"] = list(grouped.values())
        return out

    @model_validator(mode="after")
    def _sync_instance_users(self) -> RootConfig:
        for inst in self.immich_instances:
            clean_url = inst.server_url.strip().rstrip("/")
            for u in inst.users:
                u.server_url = clean_url
                u.instance_id = inst.id
                u.instance_name = inst.name
                if u.is_admin is True and u.user_type == "standard":
                    u.user_type = "admin"
        return self

    def all_profiles(self) -> list[ConversionProfile]:
        builtins = get_builtin_profiles()
        builtin_ids = {p.id for p in builtins}
        customs = [p for p in self.custom_profiles if p.id not in builtin_ids]
        return builtins + customs

    def get_profile(self, profile_id: str | None = None) -> ConversionProfile:
        pid = profile_id or self.app.active_profile_id
        for p in self.all_profiles():
            if p.id == pid:
                return p
        return get_builtin_profiles()[0]

    def get_instance(self, instance_id: str) -> ImmichInstanceConfig | None:
        return next((inst for inst in self.immich_instances if inst.id == instance_id), None)

    def iter_immich_users(
        self, include_disabled: bool = False
    ) -> list[tuple[ImmichInstanceConfig, ImmichUserConfig]]:
        pairs: list[tuple[ImmichInstanceConfig, ImmichUserConfig]] = []
        for inst in self.immich_instances:
            if not include_disabled and not inst.enabled:
                continue
            for u in inst.users:
                if not include_disabled and not u.enabled:
                    continue
                u_copy = u.model_copy(
                    update={
                        "server_url": inst.server_url.strip().rstrip("/"),
                        "instance_id": inst.id,
                        "instance_name": inst.name,
                    }
                )
                pairs.append((inst, u_copy))
        return pairs

    def find_user(self, user_id: str) -> tuple[ImmichInstanceConfig, ImmichUserConfig] | None:
        for inst, u in self.iter_immich_users(include_disabled=True):
            if u.id == user_id:
                return inst, u
        return None

    def find_user_by_name(
        self, user_name: str, instance_name: str = ""
    ) -> tuple[ImmichInstanceConfig, ImmichUserConfig] | None:
        matches = [
            (inst, u)
            for inst, u in self.iter_immich_users(include_disabled=True)
            if u.name == user_name
        ]
        if instance_name:
            for inst, u in matches:
                if inst.name == instance_name:
                    return inst, u
        return matches[0] if matches else None

    @property
    def immich_users(self) -> list[ImmichUserConfig]:
        """Flattened read-only view of all instance users with synced server_url."""
        return [u for _inst, u in self.iter_immich_users(include_disabled=True)]

    def get_primary_load_guard(self) -> tuple[ImmichInstanceConfig | None, LoadGuardConfig]:
        for inst in self.immich_instances:
            if inst.enabled and inst.load_guard.enabled:
                return inst, inst.load_guard
        for inst in self.immich_instances:
            if inst.enabled:
                return inst, inst.load_guard
        for ext in self.external_sources:
            if ext.enabled and not ext.immich_instance_id and ext.load_guard.enabled:
                return None, ext.load_guard
        if self.immich_instances:
            return self.immich_instances[0], self.immich_instances[0].load_guard
        return None, self.load_guard

    def resolve_item_profile(
        self,
        mode: str,
        item: dict[str, Any],
        fallback_profile: ConversionProfile,
        use_instance_profiles: bool = False,
    ) -> ConversionProfile:
        if not use_instance_profiles:
            return fallback_profile
        if mode == "internal":
            found = self.find_user(item.get("user_id", ""))
            inst = found[0] if found else (self.get_instance(str(item.get("instance_id"))) if item.get("instance_id") else None)
            return inst.get_effective_profile(self) if inst is not None else fallback_profile
        ext = next((e for e in self.external_sources if e.id == item.get("source_id", "")), None)
        return ext.get_effective_profile(self) if ext is not None else fallback_profile


def resolve_conversion_age_days(
    global_age_days: int,
    profile: ConversionProfile,
    override_days: int | None = None,
) -> int:
    """Resolve effective photo/video conversion minimum age in days (default 365)."""
    if override_days is not None:
        return max(0, int(override_days))
    if profile.conversion_age_days is not None:
        return max(0, int(profile.conversion_age_days))
    return max(0, int(global_age_days))


def resolve_live_photo_age_days(global_age_days: int, live_opts: LivePhotoOptions) -> int:
    """Resolve effective Live Photo minimum age in days."""
    if live_opts.age_mode == "immediate":
        return 0
    if live_opts.age_mode == "custom_days":
        return max(0, int(live_opts.custom_age_days))
    return max(0, int(global_age_days))


def get_video_suffix(video_opts: VideoConversionOptions) -> str:
    """Return the configured filename suffix for video outputs."""
    if video_opts.suffix_mode == "none":
        return ""
    if video_opts.suffix_mode == "custom":
        return video_opts.custom_suffix or ""
    return f"_{video_opts.target_codec}"


def video_already_has_target_suffix(filename: str, video_opts: VideoConversionOptions) -> bool:
    """Check whether a video's stem ends with the target suffix or any known optimized suffix (e.g. _h265)."""
    stem_lower = Path(filename).stem.lower()
    suffix = get_video_suffix(video_opts)
    if suffix and stem_lower.endswith(suffix.lower()):
        return True
    for known in video_opts.skip_optimized_suffixes:
        if known and stem_lower.endswith(known.strip().lower()):
            return True
    return False


def build_output_filename(
    original_filename: str,
    media_type: Literal["photo", "video"],
    profile: ConversionProfile,
) -> str:
    """Build deterministic target filename from original filename and profile."""
    p = Path(original_filename)
    stem = p.stem
    if media_type == "photo":
        ext = f".{profile.photo.target_format}"
        suffix = profile.photo.filename_suffix or ""
        if suffix and not stem.lower().endswith(suffix.lower()):
            stem = f"{stem}{suffix}"
        return f"{stem}{ext}"
    ext = f".{profile.video.target_container}"
    suffix = get_video_suffix(profile.video)
    if suffix and not stem.lower().endswith(suffix.lower()):
        stem = f"{stem}{suffix}"
    return f"{stem}{ext}"


def get_photo_max_dimension(photo_opts: PhotoConversionOptions) -> int | None:
    mapping = {
        "original": None,
        "4k": 3840,
        "12mp": 4032,
        "2560": 2560,
        "1080p": 1920,
        "custom": photo_opts.custom_max_px,
    }
    return mapping.get(photo_opts.max_resolution)


def get_video_max_height(video_opts: VideoConversionOptions) -> int | None:
    mapping = {
        "original": None,
        "4k": 2160,
        "1440p": 1440,
        "1080p": 1080,
        "720p": 720,
        "custom": video_opts.custom_max_height,
    }
    return mapping.get(video_opts.max_resolution)


def mask_config(cfg: RootConfig) -> dict[str, Any]:
    """Return a JSON-serializable dict of config with all secrets masked."""
    data = cfg.model_dump()
    if data.get("auth", {}).get("password_hash"):
        data["auth"]["password_hash"] = MASK_PREFIX
    if data.get("auth", {}).get("session_secret"):
        data["auth"]["session_secret"] = MASK_PREFIX
    if data["load_guard"]["ssh_password"]:
        data["load_guard"]["ssh_password"] = _mask_secret(data["load_guard"]["ssh_password"])
    for inst in data.get("immich_instances", []):
        lg = inst.get("load_guard") or {}
        if lg.get("ssh_password"):
            lg["ssh_password"] = _mask_secret(lg["ssh_password"])
        for u in inst.get("users", []):
            if u.get("api_key"):
                u["api_key"] = _mask_secret(u["api_key"])
    for ext in data["external_sources"]:
        if ext.get("smb_password"):
            ext["smb_password"] = _mask_secret(ext["smb_password"])
        if ext.get("immich_admin_api_key"):
            ext["immich_admin_api_key"] = _mask_secret(ext["immich_admin_api_key"])
        ext_lg = ext.get("load_guard") or {}
        if ext_lg.get("ssh_password"):
            ext_lg["ssh_password"] = _mask_secret(ext_lg["ssh_password"])
    if data["notifications"].get("webhook_url"):
        url = data["notifications"]["webhook_url"]
        if len(url) > 16:
            data["notifications"]["webhook_url"] = f"{url[:12]}••••{url[-4:]}"
    return data


def merge_masked_secrets(incoming: RootConfig, existing: RootConfig) -> RootConfig:
    """Restore real secrets from existing config if incoming fields carry mask tokens."""
    merged = copy.deepcopy(incoming)
    if _is_masked(merged.auth.password_hash) or not merged.auth.password_hash:
        merged.auth.password_hash = existing.auth.password_hash
    if _is_masked(merged.auth.session_secret) or not merged.auth.session_secret:
        merged.auth.session_secret = existing.auth.session_secret
    if _is_masked(merged.load_guard.ssh_password):
        merged.load_guard.ssh_password = existing.load_guard.ssh_password

    existing_instances = {inst.id: inst for inst in existing.immich_instances}
    all_existing_users = {u.id: u for _inst, u in existing.iter_immich_users(include_disabled=True)}
    for inst in merged.immich_instances:
        prev_inst = existing_instances.get(inst.id)
        if prev_inst and _is_masked(inst.load_guard.ssh_password):
            inst.load_guard.ssh_password = prev_inst.load_guard.ssh_password
        for u in inst.users:
            if _is_masked(u.api_key) and u.id in all_existing_users:
                u.api_key = all_existing_users[u.id].api_key

    existing_ext = {e.id: e for e in existing.external_sources}
    for ext in merged.external_sources:
        if ext.id in existing_ext:
            prev = existing_ext[ext.id]
            if _is_masked(ext.smb_password):
                ext.smb_password = prev.smb_password
            if _is_masked(ext.immich_admin_api_key):
                ext.immich_admin_api_key = prev.immich_admin_api_key
            if _is_masked(ext.load_guard.ssh_password):
                ext.load_guard.ssh_password = prev.load_guard.ssh_password

    if "••••" in merged.notifications.webhook_url and existing.notifications.webhook_url:
        merged.notifications.webhook_url = existing.notifications.webhook_url

    return merged


def resolve_instance_admin_credentials(
    instance: ImmichInstanceConfig,
) -> tuple[str, str, str] | None:
    """Resolve an Admin API (server_url, api_key, label) strictly from one ImmichInstanceConfig."""
    url = instance.server_url.strip().rstrip("/")
    if not url:
        return None
    for u in instance.users:
        if u.enabled and u.api_key and (u.user_type == "admin" or u.is_admin is True) and u.is_admin is not False:
            return url, u.api_key, f"{instance.name} · {u.name} (Admin)"
    for u in instance.users:
        if u.enabled and u.api_key and u.user_type == "admin":
            return url, u.api_key, f"{instance.name} · {u.name} (Admin)"
    return None


def resolve_admin_immich_credentials(
    cfg: RootConfig,
    instance: ImmichInstanceConfig | None = None,
    external_source: ExternalSourceConfig | None = None,
) -> tuple[str, str, str] | None:
    """Resolve Immich Admin API (server_url, api_key, source_label) for /api/jobs or External Library scans."""
    if instance is not None:
        return resolve_instance_admin_credentials(instance)

    if external_source is not None:
        if external_source.immich_instance_id:
            linked = cfg.get_instance(external_source.immich_instance_id)
            if linked:
                creds = resolve_instance_admin_credentials(linked)
                if creds:
                    return creds
        if external_source.immich_admin_url and external_source.immich_admin_api_key:
            return (
                external_source.immich_admin_url,
                external_source.immich_admin_api_key,
                f"External Source ({external_source.name})",
            )
        return None

    for inst in cfg.immich_instances:
        if inst.enabled:
            creds = resolve_instance_admin_credentials(inst)
            if creds:
                return creds

    for ext in cfg.external_sources:
        if ext.immich_admin_url and ext.immich_admin_api_key:
            return ext.immich_admin_url, ext.immich_admin_api_key, f"External Source ({ext.name})"

    return None


class ConfigManager:
    """Thread-safe YAML config loader/saver in ./data/config.yaml."""

    def __init__(self, config_path: Path | None = None) -> None:
        env_path = os.environ.get("IMMICHSLIM_CONFIG")
        self.config_path = Path(env_path) if env_path else (config_path or DEFAULT_CONFIG_PATH)
        self._config: RootConfig | None = None

    def _ensure_auth_defaults(self, cfg: RootConfig) -> bool:
        from backend.auth import hash_password

        changed = False
        if not cfg.auth.username:
            cfg.auth.username = "ImmichSlim"
            changed = True
        if not cfg.auth.password_hash:
            cfg.auth.password_hash = hash_password("ImmichSlim")
            cfg.auth.is_default_password = True
            changed = True
        if not cfg.auth.session_secret:
            cfg.auth.session_secret = secrets.token_urlsafe(32)
            changed = True
        return changed

    def load(self) -> RootConfig:
        if not self.config_path.exists():
            cfg = RootConfig()
            self._ensure_auth_defaults(cfg)
            self.save(cfg)
            self._config = cfg
            return cfg
        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        cfg = RootConfig.model_validate(raw)
        if self._ensure_auth_defaults(cfg):
            self.save(cfg)
        self._config = cfg
        return cfg

    def get(self) -> RootConfig:
        if self._config is None:
            return self.load()
        return self._config

    def save(self, cfg: RootConfig) -> RootConfig:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        # Preserve secrets if masked values came in
        if self._config is not None:
            cfg = merge_masked_secrets(cfg, self._config)
        data = cfg.model_dump(mode="json")
        self.config_path.write_text(
            yaml.safe_dump(data, sort_keys=False, default_flow_style=False),
            encoding="utf-8",
        )
        self._config = cfg
        return cfg
