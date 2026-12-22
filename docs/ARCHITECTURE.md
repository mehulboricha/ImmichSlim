# ImmichSlim Architecture

## 9-Stage Pipeline

1. **Load Check** — Verifies remote Immich host 1-minute load average `< max_load_threshold` (default `8.00`).
2. **Download** — Copies original asset into an isolated `./.temp/<asset_scope>/` folder.
3. **Probe** — Inspects streams, resolution, FPS, 10-bit HDR/HLG/PQ/Dolby Vision, and duration via `ffprobe` + `exiftool`.
4. **Encode / Strip Live MOV** — Runs `sips` / `pillow-heif` / `hevc_videotoolbox` / `libx265` / `libsvtav1` or performs API-safe/double-verified Live Photo `.mov` removal.
5. **Metadata** — Copies full EXIF/QuickTime/XMP/GPS/timezone tags via persistent `exiftool -stay_open`.
6. **Verify** — Validates output integrity, creation date, GPS coordinates, video duration, and minimum space savings (default `0%` — keeps any smaller converted file).
7. **Upload / Write** — Uploads to Immich (preserving Albums, Favorites, Archive status, Description) or writes back to the exact External folder.
8. **Safe Trash** — Moves original to Immich Trash (`force: false`) or `_ImmichSlim_Trash`.
9. **Temp Cleanup** — Immediately removes `./.temp/<asset_scope>/` regardless of outcome.
