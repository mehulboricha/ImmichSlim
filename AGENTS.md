# ImmichSlim — Complete Project Rebuild Prompt (`AGENTS.md`)

> **Purpose:** This document is a complete, self-contained engineering specification and rebuild prompt for **ImmichSlim**. If the repository is ever lost, feed this prompt to an AI coding agent to regenerate the entire project, architecture, UI/UX, safety guardrails, scripts, documentation, and test suite from scratch.
>
> *Maintained automatically as the project evolves. Current version: `1.2.0` (2026-12-26).*

---

## 1. Project Identity & Core Goals

Build **ImmichSlim — High-Performance Multi-User Immich Media Optimizer & Archiver**, an open-source companion application for self-hosted Immich servers running on low-power hardware (e.g., Raspberry Pi 4 4GB or home NAS).

- **Execution Model:** Runs natively on macOS (no Docker) on port `8765`, leveraging Apple Silicon hardware acceleration (`hevc_videotoolbox`, `h264_videotoolbox`, macOS `sips`), while falling back cleanly to cross-platform software engines (`libx265`, `libsvtav1`, `libx264`, `pillow-heif`, `Pillow`, `avifenc`) on Intel Macs and Linux.
- **Strict Secret Hygiene:**
  - Never hardcode personal IP addresses, usernames, Immich API keys, SMB credentials, SSH keys, or webhook URLs anywhere in code, tests, docs, or `config.example.yaml`.
  - Store runtime config at `./data/config.yaml` and SQLite state at `./data/immichslim.db` (both git-ignored).
  - Mask all secrets (`••••` + last 4 chars) when returning config over REST APIs and preserve existing real secrets if masked tokens are sent back on save.

---

## 2. Repository Structure

```text
ImmichSlim/
├── .github/
│   ├── ISSUE_TEMPLATE/ (bug_report.md, feature_request.md)
│   ├── PULL_REQUEST_TEMPLATE.md
│   └── workflows/ci.yml              # ruff, pytest, and frontend npm run build
├── backend/
│   ├── __init__.py
│   ├── auth.py                       # PBKDF2-HMAC-SHA256 password hashing & HMAC-SHA256 HttpOnly session tokens
│   ├── cli.py                        # CLI entry point (--mode, --profile, --dry-run, --strip-live-only, preflight)
│   ├── config.py                     # Pydantic config schemas, 4 built-in + custom profiles, filename builders, secret masking
│   ├── database.py                   # SQLite ./data/immichslim.db (WAL mode): jobs, asset_history, load_samples, external_probe_cache, external_hash_cache, resume/skip checks, CSV/JSON export
│   ├── duplicates.py                 # Multi-Source Duplicate Finder (Exact SHA-1 + Smart dHash/duration match across N copies, album/favorite rescue, safe trashing)
│   ├── external_source.py            # Mode 2: VolumeBackend + SmbBackend (smbprotocol), exclusions, double-verified Live Photo check, _ImmichSlim_Trash
│   ├── immich_client.py              # Mode 1: Async httpx Immich REST client, strict isExternal=false filter, API-safe Live Photo unlink+trash, album/metadata transfer, restore trash, library scan
│   ├── load_guard.py                 # HTTP (/load) & SSH (/proc/loadavg) Server Load Guard, threshold 8.00, poll interval 10s, pause/resume wait loop
│   ├── media_engine.py               # ffprobe HDR/DV inspection, ExifTool -stay_open runner, macOS sips + pillow-heif/Pillow/avifenc photo engine, VideoToolbox + libx265/libsvtav1/libx264 video engine, Smart Pre-Skip, Visual SSIM/PSNR preview, post-conversion verification
│   ├── motion_photo.py               # Android Motion Photo (.MP.jpg / embedded MP4) detection and safe stripping
│   ├── pipeline.py                   # Multi-worker asyncio/ThreadPool orchestrator, 9-stage stepper, Undo Job rollback, WebSocket event broadcast, Dry-Run report, pause/resume/stop, webhook notifications
│   ├── power_guard.py                # macOS caffeinate sleep prevention and pmset low-battery pause guard
│   ├── preflight.py                  # System health & dependency pre-flight checker
│   ├── scan_manager.py               # Background Internal/External scan coordinator with WebSocket streaming & cancel support
│   ├── scheduler.py                  # macOS launchd .plist & cron schedule generator
│   └── main.py                       # FastAPI + Uvicorn app, lifespan .temp sweep/wipe, REST API, WS /ws/events, SPA serving
├── frontend/
│   ├── index.html, package.json, tsconfig.json, vite.config.ts, tailwind.config.js, postcss.config.js
│   ├── public/                       # logo.png, favicon.ico, favicon-{16,32}.png, apple-touch-icon.png, icon-{192,512}.png, site.webmanifest
│   └── src/
│       ├── main.tsx, App.tsx, index.css
│       ├── types/index.ts
│       ├── api/client.ts
│       └── components/
│           ├── TopBar.tsx            # Live Server Load Gauge, active Profile & Encoder badge, .temp/ pill, global Dry-Run toggle
│           ├── Sidebar.tsx           # Sidebar navigation with nested Internal Trash (/internal/trash) and External Trash (/external/trash) submenus
│           ├── DashboardTab.tsx      # KPI cards, breakdowns (by user/mode/action), Smart Savings Estimator, System Pre-Flight Health
│           ├── InternalLibraryTab.tsx
│           ├── InternalTrashTab.tsx  # Dedicated Immich Trash viewer, restore, permanent delete, and empty actions
│           ├── ExternalLibraryTab.tsx
│           ├── ExternalTrashTab.tsx  # Dedicated _ImmichSlim_Trash viewer, restore, selective delete, and purge/empty actions
│           ├── DuplicateFinderTab.tsx # Multi-source Duplicate Finder (Internal users + External SMB/Volume, N-copy groups, Smart Keep presets, safe trashing)
│           ├── ProcessingStudioTab.tsx
│           ├── MetadataInspectorTab.tsx
│           ├── SettingsTab.tsx
│           ├── FolderPickerModal.tsx
│           ├── ProfileOptionsEditor.tsx
│           ├── HistoryTab.tsx
│           ├── LiveStripConfirmModal.tsx
│           └── LoginScreen.tsx       # Built-in authentication screen (default ImmichSlim / ImmichSlim)
├── scripts/
│   ├── setup.sh                      # Installs Homebrew deps (ffmpeg, exiftool, libavif, node, python), creates .venv (uv or venv), builds frontend
│   ├── start.sh                      # Checks status.sh, auto-runs setup if needed, launches uvicorn on 127.0.0.1:8765, opens browser
│   ├── status.sh                     # Checks whether this repo's uvicorn process is running (exit 0/1)
│   └── stop_force.sh                 # Gracefully stops then SIGKILLs any running ImmichSlim uvicorn/worker processes and cleans ./.temp
├── start.sh                          # Root convenience wrapper invoking scripts/start.sh
├── status.sh                         # Root convenience wrapper invoking scripts/status.sh
├── stop_force.sh                     # Root convenience wrapper invoking scripts/stop_force.sh
├── docs/
│   ├── ARCHITECTURE.md
│   ├── LIVE_PHOTOS_AND_HDR.md
│   └── screenshots/.gitkeep
├── tests/
│   ├── conftest.py
│   ├── test_profiles_and_filenames.py
│   ├── test_temp_manager.py
│   ├── test_live_photo_rules.py
│   ├── test_metadata_and_verification.py
│   ├── test_load_guard.py
│   ├── test_api_and_config.py
│   ├── test_v110_features.py
│   ├── test_data_safety_guardrails.py
│   ├── test_duplicates.py
│   └── test_auth.py
├── .gitignore, LICENSE (MIT), README.md, CONTRIBUTING.md, CHANGELOG.md, config.example.yaml, pyproject.toml, requirements.txt
└── AGENTS.md
```

---

## 3. Self-Contained `./.temp` Lifecycle (`backend/temp_manager.py`)

- Store all downloaded originals, intermediate encodes, ExifTool temp files, and `.mov` probe downloads strictly in `./.temp/` at project root (never `/tmp`).
- **1. Startup Sweep:** Call `temp_mgr.startup_sweep()` in FastAPI `lifespan` startup, CLI startup, and at the start of every `PipelineManager.start_batch()`.
- **2. Per-Asset Cleanup:** Wrap every asset in `with temp_mgr.asset_scope(key) as work_dir:` so its scratch subfolder is immediately deleted upon upload/write + verification, skip, or exception.
- **3. Shutdown / Completion Wipe:** Call `temp_mgr.shutdown_wipe()` via `atexit`, FastAPI `lifespan` exit, CLI `finally`, and batch `finally`.
- **4. UI & API Exposure:** `GET /api/temp/stats` and `POST /api/temp/clean` power the TopBar `.temp` usage pill and Settings "Clean .temp Now" button.

---

## 4. Conversion Profiles & Media Engine (`backend/config.py`, `backend/media_engine.py`)

### Built-in Profiles
1. **`immichslim_default` ("ImmichSlim Default"):** Photos -> `.heic` (Q85, original res) | Videos -> `1080p` H.265 `.mp4` (`videotoolbox`, `-q:v 65`, `-tag:v hvc1`, `preserve_10bit`, copy audio, `_h265` suffix) | Live Photos -> `keep`.
2. **`4k_archival` ("4K Archival"):** Photos -> `.heic` (Q90, original res) | Videos -> `original` H.265 `.mp4` (`preserve_10bit`, copy audio, `_h265` suffix) | Live Photos -> `keep`.
3. **`max_space_saver` ("Max Space Saver"):** Photos -> `.avif` (Q75, `12mp` = 4032px) | Videos -> `1080p` AV1 (`libsvtav1`, CRF 30, cap 30fps, `opus_128`, `_av1` suffix) | Live Photos -> `strip`.
4. **`universal_compatibility` ("Universal Compatibility"):** Photos -> `.jpg` (Q88, sRGB) | Videos -> `1080p` H.264 `.mp4` (`tonemap_sdr`, `aac_192`, `_h264` suffix) | Live Photos -> `keep`.
5. **Custom Profiles:** User-defined profiles saved in `./data/config.yaml` under `custom_profiles`.

### Video & HDR Rules
- Detect 10-bit / `bt2020` / `arib-std-b67` (HLG) / `smpte2084` (PQ) / Dolby Vision side data via `ffprobe`.
- For `preserve_10bit`: use `-profile:v main10 -pix_fmt p010le` (VideoToolbox) or `-pix_fmt yuv420p10le` (libx265/libsvtav1) plus `-color_primaries`, `-color_trc`, `-colorspace` matching source. Always pass `-tag:v hvc1` for HEVC.
- For `tonemap_sdr`: dynamically select `zscale`+`tonemap=hable` if compiled in, else `colorspace=all=bt709:iall=bt2020:fast=1,format=yuv420p`.
- Scale based on short edge (`min(width, height) > max_h`) with even `-2` dimensions so portrait iPhone 4K videos (`2160x3840`) scale cleanly to `1080x1920` without ever upscaling.
- Audio: `-c:a copy` by default with automatic retry fallback to `aac 192k` if stream copy is incompatible with container.
- Auto-skip videos whose filename stem ends with the target suffix OR any suffix in `skip_optimized_suffixes` (default: `["_h265", "_av1", "_h264", "_hevc"]` — ensuring `_h265` videos are always skipped across all profiles).
- Smart Pre-Skip (`skip_if_already_target_codec=True` by default, plus optional `skip_if_max_bitrate_mbps`) skips videos already encoded in target codec within resolution/bitrate limits.
- Space-Savings Guardrail (`PerformanceConfig.min_savings_percent`, default `0.0`): keeps every converted file strictly smaller than original; skips `new_size >= orig_size` (or `< min_savings_percent` when configured > 0) and logs the exact reason.
- Persistent Settings-Aware Skip & Resume Tracking: `compute_action_settings_signature` hashes effective per-action conversion options into `asset_history.settings_sig`; `ScanManager` (`_filter_resolved_candidates`), `cli.py` (`--include-skipped`), and `PipelineManager` (`Database.get_prior_resolution`) automatically hide/skip previously optimized or previously skipped assets under matching settings (while exposing an optional "Show previously skipped files" scan toggle & automatically re-evaluating if conversion settings change).
- Fast SMB Re-Scan Cache (`external_probe_cache` SQLite table): caches `(source_id, rel_path, size_bytes, mtime) -> duration_sec` so unchanged paired `.mov` files skip SMB download & `ffprobe` on subsequent scans.
- External Duplicate Pair Detector & Safe Trash Move: flags cases where both an original and its planned converted output (`*_h265.mp4`, etc.) already coexist (`MediaFilter: Duplicate Pairs`, `POST /api/external/trash-duplicates` verifying the converted pair still exists before moving the original to `_ImmichSlim_Trash`).
- Library Search, Sort, Quick-Select (`Top 5 / 25 / 100`), & Pagination (`25 / 50 / 100` per page) across Internal & External Library tabs (`utils/libraryView.ts`, `LibraryPagination.tsx`).
- Rich Webhook Digests (`Discord`, `Slack`, `ntfy`, `Home Assistant`) + inline **"Test Webhook"** button (`POST /api/notifications/test`).
- Processing Studio telemetry tracks live stage percentages (`Download` 20% -> `Probe` 35% -> `Encode` 55%/40..84% -> `Verify` 85% -> `Load Check` 88% -> `Upload/Write` 92% -> `Safe Trash` 97% -> `100%`) plus per-file `outcomes` (`All / Converted / Skipped / Failed` filter tabs with inline skip/error reasons and `Database.build_job_report` items).
- Visual Quality Inspector (`generate_visual_comparison` + `POST /api/inspector/visual-preview`) computes SSIM & PSNR via `ffmpeg` and returns matched before/after preview PNGs for the interactive split-slider.
- macOS `PowerGuard` (`backend/power_guard.py`) spawns `caffeinate -dimsu` during active batches and supports optional battery-level pausing.

### ExifTool `-stay_open` & Verification
- Persistent `ExifToolRunner` (`exiftool -stay_open True -@ -`) copies tags using:
  `-TagsFromFile <original> -All:All -EXIF:All -IPTC:All -XMP:All -ICC_Profile:All -QuickTime:All -Keys:All -UserData:All -QuickTime:CreateDate -QuickTime:ModifyDate -QuickTime:CreationDate -Keys:GPSCoordinates -UserData:GPSCoordinates -GPSLatitude -GPSLongitude -Make -Model -overwrite_original` and preserves file `mtime`/`atime` via `shutil.copystat`.
- Internal mode fetches the live asset record (`GET /api/assets/{id}`) and transfers `albums`, `tags` (`PUT /api/tags/assets`), `isFavorite`, `isArchived`, `description`, `rating`, `stack`, and Immich UI-edited `dateTimeOriginal`/`latitude`/`longitude` onto the replacement asset before trashing the original.
- External mode preserves companion `<rel_path>.xmp` sidecars alongside converted outputs.
- Resets `Orientation=1` if Pillow transposed pixels.
- `verify_converted_media` checks file size > 0, creation date/timezone match (`QuickTime:CreationDate` prioritized), GPS coordinates match, and video duration match before upload/write.
- **Data-Loss Prevention Guardrails:**
  - `verify_converted_media` performs full pixel decode (`Image.load()`) for photos, stream & duration verification for videos, and rejects any conversion that drops timezone offsets (`QuickTime:CreationDate`).
  - Internal Mode verifies `new_id != asset_id` and `GET /api/assets/{new_id}` (`not isTrashed`) BEFORE calling `DELETE /api/assets` (`force: false`).
  - External Mode writes atomically via `.immichslim_part` + size verification, refuses to clobber an already-existing output file, uses collision-safe timestamped backups in `_ImmichSlim_Trash`, and rolls back same-path moves on write failure.
  - Android Motion Photo parser walks outer JPEG markers (`_find_outer_jpeg_eoi`) so embedded EXIF thumbnails can never cause false-positive truncation.

---

## 5. Dual-Mode Processing & Live Photo Safety

### Mode 1: Internal Library (`backend/immich_client.py`)
- Multi-instance & multi-user architecture (`ImmichInstanceConfig` -> nested `ImmichUserConfig` with `id`, `name`, `user_type`: `admin` | `standard`, `api_key`, `enabled`), inheriting the instance's `server_url`, per-instance `active_profile_id` / `profile_override`, per-instance `LoadGuardConfig`, and linked `ExternalSourceConfig` shares (`immich_instance_id`). Legacy flat `immich_users` + global `load_guard` configs auto-migrate on load into `immich_instances`.
- Queries `POST /api/search/metadata` with `isExternal: false` and enforces `is_internal_asset()` client-side (`isExternal`, non-empty `libraryId`, `isTrashed`, `isOffline` excluded — critical because newer Immich versions return `isExternal: null` and identify external library assets via `libraryId`); scans execute asynchronously on the server via `ScanManager` (`/api/internal/scan/start`, `/api/scan/status`, `/api/scan/cancel/internal`) and continue in the background across page navigation and reloads.
- Strictly enforces each instance's `live_photo.policy` (`keep` protects Live Photos from both `.mov` stripping and still conversion; `strip` enables Live Photo `.mov` unlink+trash per `age_mode`).
- Dedicated **Internal Trash** view (`/internal/trash`) lists trashed internal assets (`POST /api/search/metadata` with `isTrashed: true`), supports per-user restore (`POST /api/internal/restore-trash`), permanent delete (`DELETE /api/assets` with `force: true`), and empty trash (`POST /api/trash/empty`).
- Independent Live Photo age evaluation via `resolve_live_photo_age_days(global_age_days, live_opts)` supporting `same_as_global`, `immediate` (0 days), and `custom_days`.
- API-Safe Live Photo Strip: `PUT /api/assets/{still_id}` with `{"livePhotoVideoId": null}`, followed by `DELETE /api/assets` with `{"ids": [live_video_id], "force": false}`.
- Standard asset replacement: downloads original to `./.temp`, converts, verifies, checks Server Load Guard, uploads via `POST /api/assets`, copies Albums (`GET /api/albums?assetId=...` -> `PUT /api/albums/{id}/assets`), Favorites, Archive (`visibility: "archive"`), Description, moves original to Immich Trash (`force: false`), and cleans `./.temp`.
- Skip assets with `deviceId == "ImmichSlim"` automatically. Preserve `rating` (`PUT /api/assets/{id}`), re-link `stack` groups (`GET /api/stacks/{id}` + `POST /api/stacks`), and support `sidecarData` on upload.
- Android Motion Photo stripping (`backend/motion_photo.py`): detects trailing MP4 boxes inside `.MP.jpg` / `MVIMG*.jpg` and strips cleanly while clearing `GCamera` XMP tags.
- One-Click Batch Rollback (`POST /api/jobs/{job_id}/undo`) and External `_ImmichSlim_Trash` Review/Restore/Purge Manager (`/api/external/trash*`).
- Rich Dry-Run Pre-Flight Impact Report (`GET /api/jobs/{job_id}/report`) with category breakdown and historical FPS runtime estimate.
- Optional Immich Server Job-Queue Guard (`check_immich_jobs` polling `GET /api/jobs`) integrated per-instance into `LoadGuard`; automatically resolves the Admin user (`user_type == "admin"` / `isAdmin=true` via `GET /api/users/me`) configured inside that same `ImmichInstanceConfig`.

### Mode 2: External Library (`backend/external_source.py`)
- Supports both `SmbBackend` (`smbprotocol`) and `VolumeBackend` (`/Volumes/...`), either **linked to an `ImmichInstanceConfig`** (`immich_instance_id`, inheriting its Profile, Load Guard, and Admin scan credentials) OR configured **Standalone** with independent `active_profile_id` / `profile_override` and per-share `LoadGuardConfig`.
- Internal & External Library pages read all age rules, profiles, exclusions, and scan toggles directly from Settings (no accidental per-page profile/age overrides).
- Folder exclusions (e.g., `immich_data`, `@eaDir`, `.Trash`, `_ImmichSlim_Trash`, `#recycle`).
- Mandatory Double-Safety Check for External Live Photos:
  1. Same-folder case-insensitive base filename pairing with `.heic/.heif/.jpg/.jpeg`.
  2. `ffprobe` duration strictly `<= external_max_duration_sec` (default `5.0s`, range `2.0s–15.0s`).
  - If paired still exists but duration > limit: DO NOT strip; surface safety warning (`Skipped Live Strip: Duration Xs > Ys limit — treated as standalone video`) and evaluate under standard video rules.
- Dedicated **External Trash** view (`/external/trash`) manages `_ImmichSlim_Trash` across all or selected external sources (`/api/external/trash`, `/api/external/trash/restore`, `/api/external/trash/delete`, `/api/external/trash/purge`).
- SMB backend (`SmbBackend`, `list_smb_shares`, `browse_smb_directory`) disables forced encryption/signing/secure-negotiate while retrying `negotiate`/`ntlm` + `require_signing` combinations and minimal directory ACL flags (`FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES`), normalizing `smb://` hosts and `/` -> `\` UNC separators in both `smb_base_path` and `rel_path`.
- Interactive Folder / SMB Share Picker modal (`FolderPickerModal`) + macOS native Finder chooser (`POST /api/external/pick-folder`).
- Background External scan runs asynchronously via `ScanManager` (`/api/external/scan/start`) while folder browsing/exclusions stay inside Settings.
- Optional post-batch `POST /api/libraries/{id}/scan` after Load Guard check.

---

## 6. Smart Server Load Guard (`backend/load_guard.py`)

- Configured **per Immich Instance** and **per standalone External Source** (HTTP endpoint `http://YOUR_SERVER_IP:9095/load` accepting `/proc/loadavg`, single float, or JSON, or SSH `/proc/loadavg`, plus optional `/api/jobs` queue cap auto-resolved from that Instance's `Admin` user), with in-app HTTP setup guide and inline probe feedback beside the Test button.
- Threshold default `8.00`, poll interval `10s`, toggleable enable/disable per instance/share.
- Green `< 5.0`, Amber `5.0–7.99`, Red `>= 8.00 — Auto-Paused`.
- Pauses workers (`Paused — Waiting for Server Load`) without failing jobs, resuming strictly when 1m load `< max_load_threshold`.

---

## 7. Authentication & Security (`backend/auth.py`)

- Default credentials: username `ImmichSlim`, password `ImmichSlim` (auto-hashed via PBKDF2-HMAC-SHA256 with random 16-byte salt on first `ConfigManager.load()`, stored in `./data/config.yaml`, with `session_secret` auto-generated).
- All `/api/*` routes (except `/api/health`, `/api/auth/status`, `/api/auth/login`, `/api/auth/logout`) and `/ws/events` WebSocket require an active `immichslim_session` HttpOnly cookie or `Authorization: Bearer` token when `auth.enabled` is `True`.
- `POST /api/auth/change-credentials` rotates username/password, clears `is_default_password`, and refreshes the session cookie. `password_hash` and `session_secret` are always masked in `GET /api/config`.
- Frontend uses clean History API per-page URLs (`/dashboard`, `/internal`, `/internal/trash`, `/external`, `/external/trash`, `/duplicates`, `/studio`, `/inspector`, `/settings/<subtab>`, `/history`) paired with FastAPI SPA fallback so browser refresh and Back/Forward navigation preserve the active view.

### Multi-Source Duplicate Finder (`/duplicates`, `backend/duplicates.py`)
- Compare any combination of enabled Immich Users (across instances) and External SMB / Mounted Volume sources (as well as within the same user/share) for `N >= 2` duplicates per group (2x, 3x, 4x, etc.).
- Three matching modes: **Fast Metadata Match (Default, Zero Downloads)** (toggles for Same Filename + Same Size, Same Base Name + `_h265`/`_av1`/`_h264`/`_hevc` Suffix, and Same Base Name + Different Extension while ignoring iOS Live Photo `.HEIC`+`.MOV` pairs, plus >24h date-mismatch warnings and on-demand per-group `POST /api/duplicates/verify-group` SHA-1 verification), **Exact SHA-1 Hash (Slow)** (Immich `checksum` + size-bucketed SMB/Volume `compute_sha1` cached in SQLite `external_hash_cache`), and **Smart Visual / Re-encode (Slower)** (Pillow 64-bit `dHash` on images/thumbnails + video stem/duration matching via Union-Find). Also includes an **Include Immich External Library** toggle (unchecked by default so read-only Immich external library files are excluded).
- Scope filters (`All`, `Same-Source`, `Cross-Source`), one-click Smart Keep presets (`Keep Highest Quality`, `Keep Smallest`, `Same-Source Extras Only`, `Keep in Preferred Source`), last-surviving-copy safety guardrail (`allow_delete_all=False` by default), optional Album/Favorite rescue onto same-user surviving assets, and zero-data-loss deletion into **Immich Trash** / **`_ImmichSlim_Trash`** (`/api/duplicates/scan/start`, `/api/duplicates/trash`, `/api/external/thumbnail`).

---

## 8. Verification Requirements

Before finalizing any change or rebuild:
1. Run `.venv/bin/ruff check backend tests` — 0 errors.
2. Run `.venv/bin/pytest -v` — all tests pass.
3. Run `cd frontend && npm run build` — TypeScript + Vite build succeeds cleanly.
4. Ensure zero personal IPs, API keys, passwords, or `./data/` / `./.temp/` files are tracked by git.
5. Update `AGENTS.md` and `CHANGELOG.md` to reflect all implemented work.
