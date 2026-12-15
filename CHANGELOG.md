# Changelog

All notable changes to **ImmichSlim** are documented in this file.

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
