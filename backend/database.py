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
                    error_message TEXT DEFAULT ''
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
                    created_at TEXT NOT NULL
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
            self._conn.commit()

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
                    status, dry_run, error_log, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def is_already_processed(
        self,
        mode: str,
        original_id: str = "",
        original_path: str = "",
        action_type: str = "",
    ) -> bool:
        """Check if a real (non-dry-run) run already succeeded for this asset."""
        with self._lock:
            if original_id:
                row = self._conn.execute(
                    """
                    SELECT 1 FROM asset_history
                    WHERE mode = ? AND original_id = ? AND action_type = ?
                      AND status = 'success' AND dry_run = 0
                    LIMIT 1
                    """,
                    (mode, original_id, action_type),
                ).fetchone()
                if row:
                    return True
            if original_path:
                row = self._conn.execute(
                    """
                    SELECT 1 FROM asset_history
                    WHERE mode = ? AND original_path = ? AND action_type = ?
                      AND status = 'success' AND dry_run = 0
                    LIMIT 1
                    """,
                    (mode, original_path, action_type),
                ).fetchone()
                if row:
                    return True
        return False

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
