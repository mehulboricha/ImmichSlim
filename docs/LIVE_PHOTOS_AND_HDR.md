# Live Photos & 10-bit HDR Preservation Guide

## 1. Live Photo -> Still Photo Safety

### Internal Library (Immich REST API)
1. Discovers still image assets with `livePhotoVideoId` set (strictly filtering `isExternal: false`).
2. Applies `live_photo_age_mode` independently from `global_age_days`:
   - `same_as_global`: Uses `global_age_days` (default 365).
   - `immediate`: Targets all Live Photos (`0` days).
   - `custom_days`: Uses `custom_age_days`.
3. Unlinks the companion video cleanly via `PUT /api/assets/{id}` (`{"livePhotoVideoId": null}`), then moves `livePhotoVideoId` to Immich Trash via `DELETE /api/assets` (`{"ids": [...], "force": false}`).

### External Library (Double-Safety Check)
A `.mov` / `.MOV` file is classified as a Live Photo companion **only** if both checks pass:
1. **Exact Still Image Pairing:** A still image with the same base filename (case-insensitive) and extension in `.heic`, `.heif`, `.jpg`, `.jpeg` exists in the exact same folder.
2. **`ffprobe` Duration Guard:** Probed duration is strictly `<= max_live_photo_duration_sec` (default `5.0s`, configurable `2.0s–15.0s`).

If Check 1 passes but Check 2 fails, stripping is **aborted** and a warning is surfaced (`Skipped Live Strip: Duration Xs > Ys limit — treated as standalone video`).

## 2. 10-bit HDR & QuickTime Timezone Handling

- Apple VideoToolbox uses `-c:v hevc_videotoolbox -profile:v main10 -pix_fmt p010le -tag:v hvc1` alongside explicit `-color_primaries`, `-color_trc`, and `-colorspace` flags copied from the `ffprobe` source stream (`bt2020`, `arib-std-b67` for HLG, `smpte2084` for PQ).
- ExifTool copies `QuickTime:CreationDate` (which carries the iOS local timezone offset) in addition to `QuickTime:CreateDate` and `GPSCoordinates`, preventing timeline shifts to UTC.
