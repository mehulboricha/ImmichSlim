# ImmichSlim

[![CI](https://github.com/mehulboricha/ImmichSlim/actions/workflows/ci.yml/badge.svg)](https://github.com/mehulboricha/ImmichSlim/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-indigo.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![Platform: macOS Apple Silicon | Linux](https://img.shields.io/badge/platform-macOS%20Apple%20Silicon%20%7C%20Linux-slate.svg)](#architecture)

**High-Performance Multi-User Immich Media Optimizer & Archiver.**

Designed for self-hosted [Immich](https://immich.app) instances running on low-power hardware (such as a **Raspberry Pi 4 4GB** or home NAS) where server-side transcoding causes thermal throttling or crashes. ImmichSlim offloads heavy media optimization onto your native **macOS Apple Silicon** workstation (`hevc_videotoolbox` & hardware-accelerated `sips`)—with clean cross-platform fallbacks (`libx265`, `libsvtav1`, `libx264`, `pillow-heif`, `Pillow`) for Linux and Intel Macs.

---

## Highlights

- **Dual-Mode Processing Architecture**
  - **Mode 1 — Internal Library (Immich REST API, Multi-User):** Processes multiple Immich users under their own personal API keys with a strict `isExternal: false` filter, transferring Albums, Favorites, Archive status, Descriptions, and safely moving originals to Immich Trash.
  - **Mode 2 — External Library (Direct SMB / Mounted Volume):** Connects directly via `smbprotocol` or native `/Volumes/...` mounts, enforces folder exclusions (`immich_data`, `@eaDir`, `.Trash`, `_ImmichSlim_Trash`), moves originals safely to `_ImmichSlim_Trash`, and optionally triggers an Immich External Library scan.
- **iOS Live Photo -> Still Photo Stripping (API-Safe & Double-Verified)**
  - **Independent Age Rule (`live_photo_age_mode`):** `same_as_global` (default), `immediate` (0 days), or `custom_days`.
  - **Internal Safety:** Unlinks `livePhotoVideoId` via `PUT /api/assets/{id}` and moves the `.mov` companion to Immich Trash (`DELETE /api/assets` with `force: false`).
  - **External Double-Safety Check:** Requires **both** exact same-folder still-image pairing (`IMG_1234.MOV` <-> `IMG_1234.HEIC/.JPG`) **and** `ffprobe` duration `<= max_live_photo_duration_sec` (default `5.0s`, configurable `2.0s–15.0s`). Longer paired videos are never stripped and surface a safety warning.
- **10-bit HDR (HLG / PQ / Dolby Vision) & Timezone Preservation**
  - Probes streams with `ffprobe`, preserves 10-bit `p010le` (`hevc_videotoolbox` `-profile:v main10 -tag:v hvc1`) and color primaries/transfer/matrix (`bt2020`, `arib-std-b67`, `smpte2084`)—never washed out!
  - Uses persistent `exiftool -stay_open` (`-TagsFromFile ... -All:All -Keys:All -QuickTime:CreationDate ...`) to preserve exact timezone offsets and GPS coordinates, verified automatically before upload/write.
- **Smart Server Load Guard**
  - Polls your Immich host's 1-minute load average via HTTP (`/load`) or SSH (`/proc/loadavg`) and automatically pauses workers above your threshold (default `8.00`), resuming only when load drops strictly below threshold.
- **Self-Contained `./.temp` Scratch Storage**
  - Never touches `/tmp`. Sweeps `./.temp` on startup, deletes each asset's temp folder immediately after completion/skip/error, and wipes `./.temp` on shutdown.
- **Flagship Dark-Mode Web GUI + CLI (`--dry-run`)**
  - Dashboard, Internal & External scanners, Live Processing Studio (WebSockets), Metadata Diff Inspector, Settings with live filename preview & `launchd`/cron schedule generator, History & Reports (CSV/JSON + Trash Restore).

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Web GUI / CLI"] --> API["FastAPI + Uvicorn (:8765)"]
    API --> LG["Server Load Guard (HTTP / SSH)"]
    API --> M1["Mode 1: Immich REST API"]
    API --> M2["Mode 2: SMB / Mounted Volume"]
    M1 --> TEMP["./.temp/ (Per-Asset Isolated Scope)"]
    M2 --> TEMP
    TEMP --> ENG["Media Engine (VideoToolbox / sips / libx265 / SVT-AV1)"]
    ENG --> EXIF["ExifTool (-stay_open) + ffprobe Verify"]
    EXIF --> DB["SQLite (./data/immichslim.db)"]
```

---

## Quick Start

```bash
git clone https://github.com/mehulboricha/ImmichSlim.git
cd ImmichSlim
./start.sh
```

`./start.sh` automatically runs `scripts/setup.sh` on first launch (checks Homebrew `ffmpeg`, `exiftool`, `node`; creates `.venv`; builds the React frontend; initializes `./data/config.yaml` from `config.example.yaml`), starts Uvicorn on `127.0.0.1:8765`, and opens `http://localhost:8765`.

- **Stop / Force-Kill:** Press `Ctrl + C` in foreground terminal, or run `./stop_force.sh` to stop (and `SIGKILL` if needed) any running ImmichSlim server/workers and clean `./.temp`.

- **Default Web GUI Login:** Username `ImmichSlim` / Password `ImmichSlim` (stored as a salted PBKDF2-HMAC-SHA256 hash in `./data/config.yaml`). Change it anytime in **Settings -> Account & Security**.

### CLI Usage

```bash
# Always test with --dry-run first
.venv/bin/python3 -m backend.cli --mode internal --dry-run

# System pre-flight dependency check
.venv/bin/python3 -m backend.cli preflight

# Strip all Live Photos immediately while keeping regular media at 365 days
.venv/bin/python3 -m backend.cli --mode internal --strip-live-only --live-age-mode immediate --dry-run
```

---

## Built-in Conversion Profiles

| Profile | Photos | Videos | Live Photos |
| :--- | :--- | :--- | :--- |
| **ImmichSlim Default** *(Default)* | `.heic` (Q85, original res) | `1080p` H.265 `.mp4` (`hevc_videotoolbox`, Q65, 10-bit HDR, copy audio, `_h265`) | Keep / Skip |
| **4K Archival** | `.heic` (Q90, original res) | Original Res H.265 `.mp4` (10-bit HDR, copy audio, `_h265`) | Keep / Skip |
| **Max Space Saver** | `.avif` (Q75, max 4032px) | `1080p` AV1 (`libsvtav1`, 30fps cap, Opus 128k, `_av1`) | Strip `.MOV` |
| **Universal Compatibility** | `.jpg` (Q88) | `1080p` H.264 `.mp4` (SDR tone-mapped, AAC 192k, `_h264`) | Keep / Skip |

---

## Live Photos, HDR & Metadata Safety

- See [docs/LIVE_PHOTOS_AND_HDR.md](docs/LIVE_PHOTOS_AND_HDR.md) for deep technical details on Immich `livePhotoVideoId` unlinking, External double-safety duration checks, VideoToolbox `p010le`/`hvc1` HDR preservation, and `QuickTime:CreationDate` timezone handling.
- See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for pipeline stages, SQLite resume state, and `./.temp` cleanup guarantees.

## Screenshots

Screenshots can be placed in [`docs/screenshots/`](docs/screenshots/).

## Safety Warnings

- **Always run `--dry-run` or `Select 5 to Test` first** on a small sample before running unattended batches.
- **Never commit `./data/config.yaml` or `./data/immichslim.db`** — both are git-ignored so personal IPs, Immich API keys, and SMB credentials never leave your machine.
- **Space-Savings Guardrail:** By default, if a converted file does not save at least `10%`, ImmichSlim discards the converted copy and leaves the original untouched.

## FAQ

- **Does ImmichSlim permanently delete my originals?**
  No. Internal mode moves originals to the Immich Trash (`force: false`) and provides a **Restore Trash** helper in History. External mode defaults to moving originals into a mirror-structured `_ImmichSlim_Trash` folder.
- **Why does a portrait 4K video become 1080×1920 instead of 608×1080?**
  ImmichSlim scales based on the shorter edge (`min(width, height)`), preserving portrait/landscape orientation and even pixel dimensions.
- **What happens if my Raspberry Pi load spikes while uploading?**
  The Server Load Guard pauses workers (`Paused — Waiting for Server Load`) when 1m load >= `8.00` and automatically resumes when load drops strictly `< 8.00`.

---

## License

MIT License — see [LICENSE](LICENSE).
