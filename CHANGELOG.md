# Changelog

All notable changes to **ImmichSlim** are documented in this file.

## [1.1.0] - 2026-12-16

### Added
- **Built-In Session Authentication (`backend/auth.py`, `LoginScreen.tsx`, `SettingsTab.tsx`):** Protects all `/api/*` endpoints and `/ws/events` with salted PBKDF2-HMAC-SHA256 password hashing and HttpOnly HMAC-SHA256 session cookies. Default credentials are `ImmichSlim` / `ImmichSlim`, with in-UI credential rotation, logout, default-password security banner, and optional disable toggle in **Settings -> Account & Security**.
- **Setup Script `libavif` (`scripts/setup.sh`):** Added `libavif` (`avifenc`) to Homebrew setup checks for hardware/CLI AVIF encoding alongside Pillow AVIF fallback.
- **Always-Skip Suffixes & Smart Pre-Skip (`backend/config.py`, `backend/media_engine.py`):** Always skips already-optimized videos ending in `_h265` (plus `_av1`, `_h264`, `_hevc`, configurable) regardless of active profile, skips assets with `deviceId == "ImmichSlim"`, and enables `skip_if_already_target_codec` by default (`should_skip_video_smart`).
- **Immich Server Job-Queue Guard & Admin Key Auto-Detection (`backend/load_guard.py`, `backend/config.py`, `SettingsTab.tsx`):** Auto-detects `isAdmin` via `GET /api/users/me` when testing connections (displaying `Admin` / `Standard User` badges) and prioritizes dedicated Load Guard Admin keys, verified Admin users, or External Source Admin keys when polling `GET /api/jobs`.
- **Per-Page URL Routing (`frontend/src/App.tsx`, `SettingsTab.tsx`):** Clean History API routes (`/dashboard`, `/internal`, `/external`, `/studio`, `/inspector`, `/settings/<subtab>`, `/history`) preserve the active page and Settings sub-tab across browser refreshes and Back/Forward navigation.
- **One-Click Batch Rollback / Undo Job (`backend/pipeline.py`, `backend/main.py`, `HistoryTab.tsx`):** Reverses completed real jobs—restoring originals from Immich Trash or `_ImmichSlim_Trash` and trashing/quarantining converted replacements.
- **Visual Before/After Quality Preview + SSIM/PSNR (`backend/media_engine.py`, `MetadataInspectorTab.tsx`):** Interactive split-slider preview with live SSIM and PSNR metrics computed in isolated `./.temp` scope.
- **macOS Sleep & Power Guard (`backend/power_guard.py`):** Automatically keeps macOS awake during active batches via `caffeinate -dimsu` and optionally pauses if MacBook battery drops below a configurable threshold.
- **Android Motion Photo Stripping (`backend/motion_photo.py`):** Detects and strips trailing embedded MP4s from `.MP.jpg` / `MVIMG*.jpg` Motion Photos (clearing `GCamera` XMP tags while preserving EXIF/GPS/dates) in both Internal and External modes.
- **External `_ImmichSlim_Trash` Review & Retention Manager (`backend/external_source.py`, `ExternalLibraryTab.tsx`):** Browse `_ImmichSlim_Trash`, restore individual files, or purge files older than 30 days.
- **Immich Rating, Stack & Sidecar Awareness (`backend/immich_client.py`):** Preserves `rating`, re-links `stack` groups on replacement, supports `sidecarData` uploads, and surfaces `STACK` / `XMP` / `★` badges.
- **Immich Server Job-Queue Guard (`backend/load_guard.py`):** Optional `GET /api/jobs` queue depth check alongside HTTP/SSH host load polling.
- **Rich Dry-Run Simulation Report (`backend/database.py`, `ProcessingStudioTab.tsx`):** Category breakdown (Photos, SDR Videos, 10-bit HDR Videos, iOS Live, Android Motion, Skipped/Failed) and estimated wall-clock runtime using historical `avg_encoding_fps`.

### Security & Data-Safety Hardening
- **Atomic Writes & No-Overwrite Guard (`backend/external_source.py`, `backend/pipeline.py`):** External writes go through `.immichslim_part` + size verification + `os.replace`/`smbclient.replace`, refuse to clobber existing output files, append timestamps on `_ImmichSlim_Trash` collisions, and automatically roll back same-path moves on write failure.
- **Remote Immich Upload Verification (`backend/pipeline.py`, `backend/immich_client.py`):** Verifies `new_id != asset_id` and `GET /api/assets/{new_id}` before trashing the original, and downloads originals via `.part` temp files.
- **Outer JPEG Marker Walker (`backend/motion_photo.py`):** Walks outer JPEG segments past APP1 EXIF thumbnails so embedded thumbnail EOIs never cause premature truncation.
- **Strict Pixel, Metadata & Timezone Verification (`backend/media_engine.py`, `backend/pipeline.py`):** Full `Image.load()` pixel verification for photos, video stream verification, expanded ExifTool copy (`-EXIF:All -IPTC:All -XMP:All -ICC_Profile:All -QuickTime:All -Keys:All -UserData:All` + `shutil.copystat`), verification of `Make`/`Model` and `OffsetTimeOriginal`, `.xmp` sidecar transfer in External mode, and Immich tag/UI-edited date/GPS/rating/stack transfer in Internal mode.

### Security & Data-Safety Hardening
- **Atomic Writes & No-Overwrite Guard (`backend/external_source.py`, `backend/pipeline.py`):** External writes go through `.immichslim_part` + size verification + `os.replace`/`smbclient.replace`, refuse to clobber existing output files, append timestamps on `_ImmichSlim_Trash` collisions, and automatically roll back same-path moves on write failure.
- **Remote Immich Upload Verification (`backend/pipeline.py`, `backend/immich_client.py`):** Verifies `new_id != asset_id` and `GET /api/assets/{new_id}` before trashing the original, and downloads originals via `.part` temp files.
- **Outer JPEG Marker Walker (`backend/motion_photo.py`):** Walks outer JPEG segments past APP1 EXIF thumbnails so embedded thumbnail EOIs never cause premature truncation.
- **Strict Pixel, Metadata & Timezone Verification (`backend/media_engine.py`, `backend/pipeline.py`):** Full `Image.load()` pixel verification for photos, video stream verification, expanded ExifTool copy (`-EXIF:All -IPTC:All -XMP:All -ICC_Profile:All -QuickTime:All -Keys:All -UserData:All` + `shutil.copystat`), verification of `Make`/`Model` and `OffsetTimeOriginal`, `.xmp` sidecar transfer in External mode, and Immich tag/UI-edited date/GPS/rating/stack transfer in Internal mode.

## [1.0.0] - 2026-12-16

### Added
- **Core Architecture:** FastAPI + Uvicorn backend (`backend/main.py`) with WebSocket real-time streaming (`/ws/events`), SQLite persistence & resume tracking (`./data/immichslim.db`), and React + Vite + Tailwind dark-mode Web GUI.
- **Self-Contained `./.temp` Lifecycle:** Startup sweep, per-asset isolated `asset_scope` cleanup on complete/skip/error, shutdown/atexit wipe, live disk usage pill, and manual "Clean .temp Now" control.
- **Native Media Engine (`backend/media_engine.py`):**
  - Video: Apple `hevc_videotoolbox` / `h264_videotoolbox` hardware encoding (`-tag:v hvc1`, 10-bit `main10` + `p010le` HDR HLG/PQ preservation) with automatic fallback to `libx265`, `libsvtav1`, and `libx264`.
  - Photo: Hardware-accelerated macOS `sips` for `.heic`/`.jpg` with `pillow-heif`, `Pillow`, and `avifenc` support.
  - Metadata: Persistent `exiftool -stay_open` copy preserving EXIF/IPTC/XMP/QuickTime creation dates + timezone offsets + GPS, followed by automated post-conversion verification.
- **Dual-Mode Processing:**
  - Mode 1 (Internal Library): Multi-user Immich REST API discovery with strict `isExternal: false` exclusion, independent Live Photo age rule, API-safe `livePhotoVideoId` unlinking + trashing, album/favorite/archive/description transfer, and Trash restore helper.
  - Mode 2 (External Library): Direct `smbprotocol` SMB & native `/Volumes/...` backend, folder exclusion toggles, mandatory double-safety Live Photo verification (same-folder still pairing + `ffprobe` duration check), mirror `_ImmichSlim_Trash`, and optional Immich External Library scan trigger.
- **Smart Server Load Guard:** HTTP and SSH 1m/5m/15m load polling with automatic worker pause/resume at configurable threshold (default `8.00`).
- **Proactive Enhancements:** System pre-flight dependency checker, Smart Storage-Savings Estimator, macOS `launchd` & `cron` schedule generator, keyboard shortcuts (`1`–`7`), and `REBUILD_PROMPT.md` project blueprint.
