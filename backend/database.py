"""SQLite persistence layer for job state, resume tracking, history, and analytics."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import DEFAULT_DB_PATH, PROJECT_ROOT


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe SQLite store at ./data/immichslim.db."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        raw = Path(db_path) if db_path else DEFAULT_DB_PATH
        if not raw.is_absolute():
            raw = (PROJECT_ROOT / raw).resolve()
        self.db_path = raw
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA busy_timeout=10000;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    total_items INTEGER NOT NULL DEFAULT 0,
                    processed_items INTEGER NOT NULL DEFAULT 0,
                    succeeded_items INTEGER NOT NULL DEFAULT 0,
                    skipped_items INTEGER NOT NULL DEFAULT 0,
                    failed_items INTEGER NOT NULL DEFAULT 0,
                    bytes_saved INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error_message TEXT DEFAULT '',
                    undone INTEGER NOT NULL DEFAULT 0,
                    report_json TEXT DEFAULT '{}',
                    pending_items_json TEXT DEFAULT '[]'
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS asset_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    user_or_share TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    original_id TEXT DEFAULT '',
                    original_path TEXT DEFAULT '',
                    new_id TEXT DEFAULT '',
                    new_path TEXT DEFAULT '',
                    original_size INTEGER NOT NULL DEFAULT 0,
                    new_size INTEGER NOT NULL DEFAULT 0,
                    bytes_saved INTEGER NOT NULL DEFAULT 0,
                    hdr_flag INTEGER NOT NULL DEFAULT 0,
                    hdr_format TEXT DEFAULT '',
                    live_photo_paired_still TEXT DEFAULT '',
                    live_photo_duration_sec REAL,
                    codec TEXT DEFAULT '',
                    encoder TEXT DEFAULT '',
                    encoding_fps REAL DEFAULT 0.0,
                    original_meta_json TEXT DEFAULT '{}',
                    new_meta_json TEXT DEFAULT '{}',
                    status TEXT NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    error_log TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    undone INTEGER NOT NULL DEFAULT 0,
                    settings_sig TEXT DEFAULT ''
                );
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_asset_history_lookup
                ON asset_history(mode, original_id, original_path, action_type, status, dry_run);
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS load_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    load_1m REAL NOT NULL,
                    load_5m REAL,
                    load_15m REAL,
                    paused INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS external_probe_cache (
                    source_id TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    mtime REAL NOT NULL,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
                    exif_create_date TEXT DEFAULT '',
                    codec TEXT DEFAULT '',
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    fps REAL NOT NULL DEFAULT 0.0,
                    is_hdr INTEGER NOT NULL DEFAULT 0,
                    bitrate_bps INTEGER NOT NULL DEFAULT 0,
                    content_id TEXT DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (source_id, rel_path)
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS external_hash_cache (
                    source_id TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    mtime REAL NOT NULL,
                    sha1_hex TEXT NOT NULL DEFAULT '',
                    dhash_hex TEXT NOT NULL DEFAULT '',
                    duration_sec REAL,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (source_id, rel_path)
                );
                """
            )
            # Safe forward migrations for existing DBs
            for stmt in (
                "ALTER TABLE jobs ADD COLUMN undone INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE jobs ADD COLUMN report_json TEXT DEFAULT '{}'",
                "ALTER TABLE jobs ADD COLUMN pending_items_json TEXT DEFAULT '[]'",
                "ALTER TABLE asset_history ADD COLUMN undone INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE asset_history ADD COLUMN settings_sig TEXT DEFAULT ''",
                "ALTER TABLE external_probe_cache ADD COLUMN exif_create_date TEXT DEFAULT ''",
                "ALTER TABLE external_probe_cache ADD COLUMN codec TEXT DEFAULT ''",
                "ALTER TABLE external_probe_cache ADD COLUMN width INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE external_probe_cache ADD COLUMN height INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE external_probe_cache ADD COLUMN fps REAL NOT NULL DEFAULT 0.0",
                "ALTER TABLE external_probe_cache ADD COLUMN is_hdr INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE external_probe_cache ADD COLUMN bitrate_bps INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE external_probe_cache ADD COLUMN content_id TEXT DEFAULT ''",
            ):
                try:
                    cur.execute(stmt)
                except sqlite3.OperationalError:
                    pass
            self._conn.commit()
        self.prune_old_load_samples(days=7)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def create_job(
        self,
        mode: str,
        source_name: str,
        profile_id: str,
        dry_run: bool,
        total_items: int = 0,
        job_id: str | None = None,
    ) -> str:
        jid = job_id or f"job-{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (id, mode, source_name, profile_id, dry_run, status, total_items, started_at)
                VALUES (?, ?, ?, ?, ?, 'running', ?, ?)
                """,
                (jid, mode, source_name, profile_id, int(dry_run), total_items, _utc_now_iso()),
            )
            self._conn.commit()
        return jid

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {
            "status",
            "total_items",
            "processed_items",
            "succeeded_items",
            "skipped_items",
            "failed_items",
            "bytes_saved",
            "finished_at",
            "error_message",
            "undone",
            "report_json",
            "pending_items_json",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [job_id]
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {set_clause} WHERE id = ?", values)
            self._conn.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return dict(row) if row else None

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def record_asset(self, record: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO asset_history (
                    job_id, mode, action_type, user_or_share, profile_id,
                    original_id, original_path, new_id, new_path,
                    original_size, new_size, bytes_saved,
                    hdr_flag, hdr_format, live_photo_paired_still, live_photo_duration_sec,
                    codec, encoder, encoding_fps,
                    original_meta_json, new_meta_json,
                    status, dry_run, error_log, created_at, settings_sig
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.get("job_id", ""),
                    record.get("mode", ""),
                    record.get("action_type", ""),
                    record.get("user_or_share", ""),
                    record.get("profile_id", ""),
                    record.get("original_id", ""),
                    record.get("original_path", ""),
                    record.get("new_id", ""),
                    record.get("new_path", ""),
                    int(record.get("original_size", 0)),
                    int(record.get("new_size", 0)),
                    int(record.get("bytes_saved", 0)),
                    int(bool(record.get("hdr_flag", False))),
                    record.get("hdr_format", ""),
                    record.get("live_photo_paired_still", ""),
                    record.get("live_photo_duration_sec"),
                    record.get("codec", ""),
                    record.get("encoder", ""),
                    float(record.get("encoding_fps", 0.0)),
                    json.dumps(record.get("original_meta", {})),
                    json.dumps(record.get("new_meta", {})),
                    record.get("status", "success"),
                    int(bool(record.get("dry_run", False))),
                    record.get("error_log", ""),
                    record.get("created_at") or _utc_now_iso(),
                    record.get("settings_sig", ""),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    @staticmethod
    def _skip_row_matches_settings(
        row_profile_id: str,
        row_settings_sig: str,
        row_error_log: str,
        profile_id: str,
        settings_sig: str,
        min_savings_percent: float,
    ) -> bool:
        if settings_sig and row_settings_sig:
            return row_settings_sig == settings_sig
        # Legacy rows recorded before settings_sig existed:
        # match profile_id, except allow re-checking old "minimal savings" skips when min_savings_percent is now 0.
        if profile_id and row_profile_id and row_profile_id != profile_id:
            return False
        if min_savings_percent <= 0 and "minimal savings" in (row_error_log or "").lower():
            return False
        return True

    def get_prior_resolution(
        self,
        mode: str,
        original_id: str = "",
        original_path: str = "",
        action_type: str = "",
        user_or_share: str = "",
        profile_id: str = "",
        settings_sig: str = "",
        min_savings_percent: float = 0.0,
        include_skipped: bool = True,
    ) -> dict[str, str] | None:
        """Return prior resolution ('success' or matching 'skipped') from non-dry-run history."""
        with self._lock:
            rows: list[sqlite3.Row] = []
            if original_id:
                rows = self._conn.execute(
                    """
                    SELECT status, profile_id, settings_sig, error_log FROM asset_history
                    WHERE mode = ? AND original_id = ? AND action_type = ?
                      AND status IN ('success', 'skipped') AND dry_run = 0 AND undone = 0
                    ORDER BY id DESC LIMIT 10
                    """,
                    (mode, original_id, action_type),
                ).fetchall()
            if not rows and original_path:
                if user_or_share:
                    rows = self._conn.execute(
                        """
                        SELECT status, profile_id, settings_sig, error_log FROM asset_history
                        WHERE mode = ? AND user_or_share = ? AND original_path = ? AND action_type = ?
                          AND status IN ('success', 'skipped') AND dry_run = 0 AND undone = 0
                        ORDER BY id DESC LIMIT 10
                        """,
                        (mode, user_or_share, original_path, action_type),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        """
                        SELECT status, profile_id, settings_sig, error_log FROM asset_history
                        WHERE mode = ? AND original_path = ? AND action_type = ?
                          AND status IN ('success', 'skipped') AND dry_run = 0 AND undone = 0
                        ORDER BY id DESC LIMIT 10
                        """,
                        (mode, original_path, action_type),
                    ).fetchall()

            for row in rows:
                if row["status"] == "success":
                    return {"status": "success", "reason": "Already optimized in a previous run"}
            if include_skipped:
                for row in rows:
                    if row["status"] == "skipped" and self._skip_row_matches_settings(
                        row["profile_id"] or "",
                        row["settings_sig"] or "",
                        row["error_log"] or "",
                        profile_id,
                        settings_sig,
                        min_savings_percent,
                    ):
                        detail = row["error_log"] or "Previously skipped with same settings"
                        return {"status": "skipped", "reason": f"Previously skipped ({detail})"}
        return None

    def load_resolved_index(
        self,
        mode: str,
    ) -> tuple[dict[tuple[str, str], list[dict[str, str]]], dict[tuple[str, str, str], list[dict[str, str]]]]:
        """Batch-load prior real successes & skips for fast scan filtering."""
        by_id: dict[tuple[str, str], list[dict[str, str]]] = {}
        by_path: dict[tuple[str, str, str], list[dict[str, str]]] = {}
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT original_id, original_path, user_or_share, action_type,
                       status, profile_id, settings_sig, error_log
                FROM asset_history
                WHERE mode = ? AND status IN ('success', 'skipped') AND dry_run = 0 AND undone = 0
                ORDER BY id DESC
                """,
                (mode,),
            ).fetchall()
        for r in rows:
            entry = {
                "status": r["status"] or "",
                "profile_id": r["profile_id"] or "",
                "settings_sig": r["settings_sig"] or "",
                "error_log": r["error_log"] or "",
            }
            oid = r["original_id"] or ""
            opath = r["original_path"] or ""
            ush = r["user_or_share"] or ""
            act = r["action_type"] or ""
            if oid:
                by_id.setdefault((oid, act), []).append(entry)
            if opath:
                by_path.setdefault((ush, opath, act), []).append(entry)
        return by_id, by_path

    def is_already_processed(
        self,
        mode: str,
        original_id: str = "",
        original_path: str = "",
        action_type: str = "",
        user_or_share: str = "",
        profile_id: str = "",
        settings_sig: str = "",
        min_savings_percent: float = 0.0,
        include_skipped: bool = True,
    ) -> bool:
        """Check if a real (non-dry-run) run already succeeded or skipped for this asset."""
        return (
            self.get_prior_resolution(
                mode=mode,
                original_id=original_id,
                original_path=original_path,
                action_type=action_type,
                user_or_share=user_or_share,
                profile_id=profile_id,
                settings_sig=settings_sig,
                min_savings_percent=min_savings_percent,
                include_skipped=include_skipped,
            )
            is not None
        )

    def query_history(
        self,
        mode: str | None = None,
        action_type: str | None = None,
        profile_id: str | None = None,
        status: str | None = None,
        search: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if mode and mode != "all":
            clauses.append("mode = ?")
            params.append(mode)
        if action_type and action_type != "all":
            clauses.append("action_type = ?")
            params.append(action_type)
        if profile_id and profile_id != "all":
            clauses.append("profile_id = ?")
            params.append(profile_id)
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if search:
            clauses.append("(original_path LIKE ? OR original_id LIKE ? OR user_or_share LIKE ? OR error_log LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM asset_history {where} ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["original_meta"] = json.loads(d.pop("original_meta_json", "{}") or "{}")
                d["new_meta"] = json.loads(d.pop("new_meta_json", "{}") or "{}")
                d["hdr_flag"] = bool(d["hdr_flag"])
                d["dry_run"] = bool(d["dry_run"])
                out.append(d)
            return out

    def get_dashboard_stats(self) -> dict[str, Any]:
        with self._lock:
            totals = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_records,
                    COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN 1 ELSE 0 END), 0) AS total_succeeded,
                    COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN original_size ELSE 0 END), 0) AS total_original_bytes,
                    COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN new_size ELSE 0 END), 0) AS total_new_bytes,
                    COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN bytes_saved ELSE 0 END), 0) AS total_bytes_saved,
                    COALESCE(SUM(CASE WHEN action_type = 'live_photo_strip' AND status = 'success' AND dry_run = 0 THEN 1 ELSE 0 END), 0) AS live_photos_stripped,
                    COALESCE(SUM(CASE WHEN action_type = 'live_photo_strip' AND status = 'success' AND dry_run = 0 THEN bytes_saved ELSE 0 END), 0) AS live_photo_bytes_saved,
                    COALESCE(AVG(CASE WHEN encoding_fps > 0 AND status = 'success' THEN encoding_fps END), 0.0) AS avg_encoding_fps,
                    COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS total_failed
                FROM asset_history
                """
            ).fetchone()

            by_user = self._conn.execute(
                """
                SELECT user_or_share AS label,
                       COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN bytes_saved ELSE 0 END), 0) AS bytes_saved
                FROM asset_history
                GROUP BY user_or_share
                """
            ).fetchall()

            by_mode = self._conn.execute(
                """
                SELECT mode AS label,
                       COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN bytes_saved ELSE 0 END), 0) AS bytes_saved
                FROM asset_history
                GROUP BY mode
                """
            ).fetchall()

            by_action = self._conn.execute(
                """
                SELECT action_type AS label,
                       COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN status = 'success' AND dry_run = 0 THEN bytes_saved ELSE 0 END), 0) AS bytes_saved
                FROM asset_history
                GROUP BY action_type
                """
            ).fetchall()

            t = dict(totals) if totals else {}
            orig_b = t.get("total_original_bytes", 0) or 0
            saved_b = t.get("total_bytes_saved", 0) or 0
            saved_pct = (saved_b / orig_b * 100.0) if orig_b > 0 else 0.0

        return {
            "total_records": t.get("total_records", 0),
            "total_succeeded": t.get("total_succeeded", 0),
            "total_failed": t.get("total_failed", 0),
            "total_original_bytes": orig_b,
            "total_new_bytes": t.get("total_new_bytes", 0) or 0,
            "total_bytes_saved": saved_b,
            "saved_percent": round(saved_pct, 2),
            "live_photos_stripped": t.get("live_photos_stripped", 0),
            "live_photo_bytes_saved": t.get("live_photo_bytes_saved", 0) or 0,
            "avg_encoding_fps": round(float(t.get("avg_encoding_fps", 0.0) or 0.0), 1),
            "by_user": [dict(r) for r in by_user],
            "by_mode": [dict(r) for r in by_mode],
            "by_action": [dict(r) for r in by_action],
        }

    def get_cached_probe(self, source_id: str) -> dict[str, dict[str, Any]]:
        """Load extended cached probe metadata for an external source."""
        if not source_id:
            return {}
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT rel_path, size_bytes, mtime, duration_sec, exif_create_date,
                       codec, width, height, fps, is_hdr, bitrate_bps, content_id
                FROM external_probe_cache WHERE source_id = ?
                """,
                (source_id,),
            ).fetchall()
        return {
            r["rel_path"]: {
                "size_bytes": int(r["size_bytes"]),
                "mtime": float(r["mtime"]),
                "duration_sec": float(r["duration_sec"]),
                "exif_create_date": str(r["exif_create_date"] or ""),
                "codec": str(r["codec"] or ""),
                "width": int(r["width"] or 0),
                "height": int(r["height"] or 0),
                "fps": float(r["fps"] or 0.0),
                "is_hdr": bool(r["is_hdr"]),
                "bitrate_bps": int(r["bitrate_bps"] or 0),
                "content_id": str(r["content_id"] or ""),
            }
            for r in rows
        }

    def upsert_probe_entries(self, source_id: str, entries: list[dict[str, Any]]) -> None:
        """Batch-store extended probe metadata keyed by (source_id, rel_path)."""
        if not source_id or not entries:
            return
        now_iso = _utc_now_iso()
        payload = [
            (
                source_id,
                str(e["rel_path"]),
                int(e.get("size_bytes", 0)),
                float(e.get("mtime", 0.0)),
                float(e.get("duration_sec", 0.0)),
                str(e.get("exif_create_date", "")),
                str(e.get("codec", "")),
                int(e.get("width", 0)),
                int(e.get("height", 0)),
                float(e.get("fps", 0.0)),
                int(bool(e.get("is_hdr", False))),
                int(e.get("bitrate_bps", 0)),
                str(e.get("content_id", "")),
                now_iso,
            )
            for e in entries
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO external_probe_cache (
                    source_id, rel_path, size_bytes, mtime, duration_sec,
                    exif_create_date, codec, width, height, fps, is_hdr,
                    bitrate_bps, content_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, rel_path) DO UPDATE SET
                    size_bytes = excluded.size_bytes,
                    mtime = excluded.mtime,
                    duration_sec = excluded.duration_sec,
                    exif_create_date = CASE WHEN excluded.exif_create_date != '' THEN excluded.exif_create_date ELSE external_probe_cache.exif_create_date END,
                    codec = CASE WHEN excluded.codec != '' THEN excluded.codec ELSE external_probe_cache.codec END,
                    width = CASE WHEN excluded.width > 0 THEN excluded.width ELSE external_probe_cache.width END,
                    height = CASE WHEN excluded.height > 0 THEN excluded.height ELSE external_probe_cache.height END,
                    fps = CASE WHEN excluded.fps > 0 THEN excluded.fps ELSE external_probe_cache.fps END,
                    is_hdr = CASE WHEN excluded.is_hdr = 1 THEN 1 ELSE external_probe_cache.is_hdr END,
                    bitrate_bps = CASE WHEN excluded.bitrate_bps > 0 THEN excluded.bitrate_bps ELSE external_probe_cache.bitrate_bps END,
                    content_id = CASE WHEN excluded.content_id != '' THEN excluded.content_id ELSE external_probe_cache.content_id END,
                    updated_at = excluded.updated_at
                """,
                payload,
            )
            self._conn.commit()

    def get_cached_mov_durations(self, source_id: str) -> dict[str, tuple[int, float, float]]:
        """Load cached (size_bytes, mtime, duration_sec) for an external source."""
        if not source_id:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT rel_path, size_bytes, mtime, duration_sec FROM external_probe_cache WHERE source_id = ?",
                (source_id,),
            ).fetchall()
        return {
            r["rel_path"]: (int(r["size_bytes"]), float(r["mtime"]), float(r["duration_sec"]))
            for r in rows
        }

    def upsert_mov_durations(
        self,
        source_id: str,
        entries: list[tuple[str, int, float, float]],
    ) -> None:
        """Batch-store probed .mov durations keyed by (source_id, rel_path)."""
        if not source_id or not entries:
            return
        now_iso = _utc_now_iso()
        payload = [
            (source_id, rel_path, int(size_bytes), float(mtime), float(dur), now_iso)
            for rel_path, size_bytes, mtime, dur in entries
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO external_probe_cache (source_id, rel_path, size_bytes, mtime, duration_sec, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, rel_path) DO UPDATE SET
                    size_bytes = excluded.size_bytes,
                    mtime = excluded.mtime,
                    duration_sec = excluded.duration_sec,
                    updated_at = excluded.updated_at
                """,
                payload,
            )
            self._conn.commit()

    def get_cached_file_hashes(self, source_id: str) -> dict[str, dict[str, Any]]:
        """Load cached (size_bytes, mtime, sha1_hex, dhash_hex, duration_sec, width, height) for external dedup."""
        if not source_id:
            return {}
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT rel_path, size_bytes, mtime, sha1_hex, dhash_hex, duration_sec, width, height
                FROM external_hash_cache WHERE source_id = ?
                """,
                (source_id,),
            ).fetchall()
        return {
            r["rel_path"]: {
                "size_bytes": int(r["size_bytes"]),
                "mtime": float(r["mtime"]),
                "sha1_hex": r["sha1_hex"] or "",
                "dhash_hex": r["dhash_hex"] or "",
                "duration_sec": float(r["duration_sec"]) if r["duration_sec"] is not None else None,
                "width": int(r["width"] or 0),
                "height": int(r["height"] or 0),
            }
            for r in rows
        }

    def upsert_file_hashes(
        self,
        source_id: str,
        entries: list[dict[str, Any]],
    ) -> None:
        """Batch-store file hashes / dHashes keyed by (source_id, rel_path)."""
        if not source_id or not entries:
            return
        now_iso = _utc_now_iso()
        payload = [
            (
                source_id,
                str(e["rel_path"]),
                int(e["size_bytes"]),
                float(e["mtime"]),
                str(e.get("sha1_hex") or ""),
                str(e.get("dhash_hex") or ""),
                float(e["duration_sec"]) if e.get("duration_sec") is not None else None,
                int(e.get("width") or 0),
                int(e.get("height") or 0),
                now_iso,
            )
            for e in entries
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO external_hash_cache (
                    source_id, rel_path, size_bytes, mtime, sha1_hex, dhash_hex,
                    duration_sec, width, height, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, rel_path) DO UPDATE SET
                    size_bytes = excluded.size_bytes,
                    mtime = excluded.mtime,
                    sha1_hex = CASE WHEN excluded.sha1_hex != '' THEN excluded.sha1_hex ELSE external_hash_cache.sha1_hex END,
                    dhash_hex = CASE WHEN excluded.dhash_hex != '' THEN excluded.dhash_hex ELSE external_hash_cache.dhash_hex END,
                    duration_sec = COALESCE(excluded.duration_sec, external_hash_cache.duration_sec),
                    width = CASE WHEN excluded.width > 0 THEN excluded.width ELSE external_hash_cache.width END,
                    height = CASE WHEN excluded.height > 0 THEN excluded.height ELSE external_hash_cache.height END,
                    updated_at = excluded.updated_at
                """,
                payload,
            )
            self._conn.commit()

    def record_load_sample(
        self,
        load_1m: float,
        load_5m: float | None = None,
        load_15m: float | None = None,
        paused: bool = False,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO load_samples (timestamp, load_1m, load_5m, load_15m, paused)
                VALUES (?, ?, ?, ?, ?)
                """,
                (_utc_now_iso(), load_1m, load_5m, load_15m, int(paused)),
            )
            # Keep last 500 samples to prevent unbounded DB growth
            self._conn.execute(
                """
                DELETE FROM load_samples WHERE id NOT IN (
                    SELECT id FROM load_samples ORDER BY id DESC LIMIT 500
                )
                """
            )
            self._conn.commit()

    def prune_old_load_samples(self, days: int = 7) -> int:
        """Delete load_samples older than N days to keep SQLite compact."""
        from datetime import timedelta

        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._lock:
            cur = self._conn.execute("DELETE FROM load_samples WHERE timestamp < ?", (cutoff,))
            self._conn.commit()
            return int(cur.rowcount or 0)

    def create_vacuum_backup(self, out_path: Path) -> Path:
        """Create a consistent online SQLite snapshot via VACUUM INTO."""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()
        escaped = str(out_path.resolve()).replace("'", "''")
        with self._lock:
            self._conn.execute(f"VACUUM INTO '{escaped}'")
        return out_path

    def mark_stale_jobs_interrupted(self) -> int:
        """Transition any running/paused jobs left over from a crash to 'interrupted'."""
        now_iso = _utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE jobs SET status = 'interrupted', finished_at = ?
                WHERE status IN ('running', 'paused')
                """,
                (now_iso,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def get_interrupted_jobs(self, limit: int = 10) -> list[dict[str, Any]]:
        """Return recent interrupted jobs that have saved pending items."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, mode, source_name, profile_id, dry_run, status,
                       total_items, processed_items, succeeded_items, skipped_items, failed_items,
                       started_at, finished_at
                FROM jobs
                WHERE status = 'interrupted'
                ORDER BY started_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_load_samples(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM load_samples ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def export_history_csv(self) -> str:
        rows = self.query_history(limit=10000)
        buf = io.StringIO()
        fieldnames = [
            "id",
            "job_id",
            "mode",
            "action_type",
            "user_or_share",
            "profile_id",
            "original_id",
            "original_path",
            "new_id",
            "new_path",
            "original_size",
            "new_size",
            "bytes_saved",
            "hdr_flag",
            "hdr_format",
            "live_photo_paired_still",
            "live_photo_duration_sec",
            "codec",
            "encoder",
            "encoding_fps",
            "status",
            "dry_run",
            "error_log",
            "created_at",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in fieldnames})
        return buf.getvalue()

    def get_job_assets(self, job_id: str, only_succeeded: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM asset_history WHERE job_id = ?"
            if only_succeeded:
                sql += " AND status = 'success' AND dry_run = 0 AND undone = 0"
            sql += " ORDER BY id ASC"
            rows = self._conn.execute(sql, (job_id,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["original_meta"] = json.loads(d.pop("original_meta_json", "{}") or "{}")
                d["new_meta"] = json.loads(d.pop("new_meta_json", "{}") or "{}")
                d["hdr_flag"] = bool(d["hdr_flag"])
                d["dry_run"] = bool(d["dry_run"])
                d["undone"] = bool(d.get("undone", 0))
                out.append(d)
            return out

    def mark_job_undone(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE jobs SET undone = 1, status = 'undone' WHERE id = ?", (job_id,))
            self._conn.execute("UPDATE asset_history SET undone = 1 WHERE job_id = ?", (job_id,))
            self._conn.commit()

    def build_job_report(self, job_id: str) -> dict[str, Any]:
        """Build a detailed simulation/impact report with category breakdown and runtime estimate."""
        job = self.get_job(job_id)
        if not job:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM asset_history WHERE job_id = ?", (job_id,)
            ).fetchall()
            avg_fps_row = self._conn.execute(
                "SELECT COALESCE(AVG(CASE WHEN encoding_fps > 0 THEN encoding_fps END), 60.0) AS fps FROM asset_history WHERE status = 'success'"
            ).fetchone()
            avg_fps = float(avg_fps_row["fps"]) if avg_fps_row and avg_fps_row["fps"] else 60.0

        photos = 0
        sdr_videos = 0
        hdr_videos = 0
        ios_live = 0
        android_motion = 0
        skipped = 0
        failed = 0
        est_orig_bytes = 0
        est_saved_bytes = 0

        report_items: list[dict[str, Any]] = []
        for r in rows:
            st = r["status"]
            at = r["action_type"]
            report_items.append(
                {
                    "filename": Path(r["original_path"]).name if r["original_path"] else "",
                    "original_path": r["original_path"] or "",
                    "new_path": r["new_path"] or "",
                    "action_type": at or "",
                    "user_or_share": r["user_or_share"] or "",
                    "original_size": int(r["original_size"] or 0),
                    "new_size": int(r["new_size"] or 0),
                    "bytes_saved": int(r["bytes_saved"] or 0),
                    "status": st,
                    "reason": r["error_log"] or "",
                    "codec": r["codec"] or "",
                    "encoding_fps": float(r["encoding_fps"] or 0.0),
                }
            )
            if st == "skipped":
                skipped += 1
                continue
            if st == "failed":
                failed += 1
                continue
            est_orig_bytes += int(r["original_size"] or 0)
            est_saved_bytes += int(r["bytes_saved"] or 0)
            if at == "photo_convert":
                photos += 1
            elif at == "video_convert":
                if r["hdr_flag"]:
                    hdr_videos += 1
                else:
                    sdr_videos += 1
            elif at == "live_photo_strip":
                ios_live += 1
            elif at == "android_motion_strip":
                android_motion += 1

        user_cutoffs: dict[str, str] = {}
        if job["mode"] == "internal":
            for r in rows:
                if r["status"] == "success" and r["action_type"] in (
                    "photo_convert",
                    "video_convert",
                    "android_motion_strip",
                ):
                    u_name = str(r["user_or_share"] or "")
                    if not u_name:
                        continue
                    dt_str = ""
                    try:
                        om = json.loads(r["original_meta_json"] or "{}")
                        dt_str = str(om.get("creation_date") or om.get("created_at") or "")
                    except Exception:
                        pass
                    if not dt_str:
                        dt_str = str(r["created_at"] or "")
                    day = dt_str[:10] if len(dt_str) >= 10 else ""
                    if day and day > user_cutoffs.get(u_name, ""):
                        user_cutoffs[u_name] = day

        safe_iphone_cutoffs = [
            {"user": u, "cutoff_date": d} for u, d in sorted(user_cutoffs.items())
        ]

        # Heuristic runtime estimate: ~0.4s/photo, ~0.2s/live strip, videos based on avg_fps (assume ~45s avg clip at 30fps = 1350 frames)
        est_seconds = photos * 0.4 + (ios_live + android_motion) * 0.2 + (sdr_videos + hdr_videos) * (1350.0 / max(10.0, avg_fps))
        return {
            "job_id": job_id,
            "mode": job["mode"],
            "profile_id": job["profile_id"],
            "dry_run": bool(job["dry_run"]),
            "total_items": job["total_items"],
            "photos": photos,
            "sdr_videos": sdr_videos,
            "hdr_videos": hdr_videos,
            "ios_live_photos": ios_live,
            "android_motion_photos": android_motion,
            "skipped": skipped,
            "failed": failed,
            "estimated_original_bytes": est_orig_bytes,
            "estimated_saved_bytes": est_saved_bytes,
            "estimated_saved_gb": round(est_saved_bytes / (1024**3), 2),
            "historical_avg_fps": round(avg_fps, 1),
            "estimated_runtime_minutes": round(est_seconds / 60.0, 1),
            "safe_iphone_cutoffs": safe_iphone_cutoffs,
            "items": report_items,
        }
