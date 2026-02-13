"""
SQLite audit log service.

Stores actions for per-user history view.
"""

from __future__ import annotations

import gzip
import json
import logging
from datetime import datetime
from pathlib import Path

import aiosqlite

from config.settings import settings

logger = logging.getLogger(__name__)

_initialized = False


async def _ensure_columns(db: aiosqlite.Connection) -> None:
    cursor = await db.execute("PRAGMA table_info(audit_log)")
    rows = await cursor.fetchall()
    cols = {r[1] for r in rows}

    if "user_name" not in cols:
        await db.execute("ALTER TABLE audit_log ADD COLUMN user_name TEXT")
    if "params" not in cols:
        await db.execute("ALTER TABLE audit_log ADD COLUMN params TEXT")
    if "success" not in cols:
        await db.execute("ALTER TABLE audit_log ADD COLUMN success INTEGER")
    if "error" not in cols:
        await db.execute("ALTER TABLE audit_log ADD COLUMN error TEXT")
    if "target_login" not in cols:
        await db.execute("ALTER TABLE audit_log ADD COLUMN target_login TEXT")


async def _ensure_table() -> None:
    global _initialized
    if _initialized:
        return

    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                user_id INTEGER,
                user_name TEXT,
                command TEXT,
                params TEXT,
                success INTEGER,
                error TEXT,
                target_login TEXT
            )
            """
        )
        await _ensure_columns(db)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_audit_target ON audit_log (target_login)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log (timestamp)")
        await db.commit()

    _initialized = True


async def log_user_action(
    user_id: int,
    user_name: str,
    command: str,
    params: str,
    success: bool,
    error: str | None = None,
    target_login: str | None = None,
) -> None:
    await _ensure_table()

    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            await db.execute(
                """
                INSERT INTO audit_log
                    (timestamp, user_id, user_name, command, params, success, error, target_login)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    datetime.now().isoformat(timespec="seconds"),
                    user_id,
                    user_name,
                    command,
                    params,
                    1 if success else 0,
                    error,
                    target_login.lower() if target_login else None,
                ),
            )
            await db.commit()
    except Exception:
        logger.exception("Failed to write audit log")


async def get_user_history(login: str, limit: int = 20) -> list[dict]:
    await _ensure_table()

    login_l = login.lower()
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT timestamp, user_name, command, params, success, error
                FROM audit_log
                WHERE target_login = ? OR lower(params) LIKE ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (login_l, f"%{login_l}%", limit),
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]
    except Exception:
        logger.exception("Failed to read audit log")
        return []


async def cleanup_audit_log(retention_days: int) -> int:
    """Delete audit_log entries older than retention_days. Returns rows removed."""
    if retention_days <= 0:
        return 0

    await _ensure_table()
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            cursor = await db.execute(
                """
                DELETE FROM audit_log
                WHERE datetime(timestamp) < datetime('now', ?)
                """,
                (f"-{int(retention_days)} days",),
            )
            await db.commit()
            return cursor.rowcount or 0
    except Exception:
        logger.exception("Failed to cleanup audit log")
        return 0


async def archive_and_cleanup_audit_log(retention_days: int, archive_dir: Path | None = None) -> int:
    """Archive old audit_log rows to gz JSONL then delete them. Returns rows removed."""
    if retention_days <= 0:
        return 0

    await _ensure_table()
    archive_dir = archive_dir or (settings.db.resolved_path.parent / "audit_archive")
    archive_dir.mkdir(parents=True, exist_ok=True)

    ts_label = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_path = archive_dir / f"audit_log_{ts_label}.jsonl.gz"

    rows_deleted = 0
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT timestamp, user_id, user_name, command, params, success, error, target_login
                FROM audit_log
                WHERE datetime(timestamp) < datetime('now', ?)
                ORDER BY timestamp ASC
                """,
                (f"-{int(retention_days)} days",),
            )

            wrote_any = False
            with gzip.open(archive_path, "wt", encoding="utf-8") as gz:
                while True:
                    rows = await cursor.fetchmany(1000)
                    if not rows:
                        break
                    for r in rows:
                        gz.write(json.dumps(dict(r), ensure_ascii=False) + "\n")
                        wrote_any = True

            if not wrote_any:
                try:
                    archive_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return 0

            del_cursor = await db.execute(
                """
                DELETE FROM audit_log
                WHERE datetime(timestamp) < datetime('now', ?)
                """,
                (f"-{int(retention_days)} days",),
            )
            await db.commit()
            rows_deleted = del_cursor.rowcount or 0

    except Exception:
        logger.exception("Failed to archive and cleanup audit log")
        return 0

    return rows_deleted


def _export_state_path(archive_dir: Path) -> Path:
    return archive_dir / ".audit_export_state.json"


def _read_last_export_ts(state_path: Path) -> float | None:
    try:
        if not state_path.exists():
            return None
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return float(data.get("last_export_ts") or 0) or None
    except Exception:
        return None


def _write_last_export_ts(state_path: Path, ts: float) -> None:
    try:
        state_path.write_text(json.dumps({"last_export_ts": ts}), encoding="utf-8")
    except Exception:
        logger.warning("Failed to persist audit export state")


async def export_audit_db(archive_dir: Path | None = None, compress: bool = True) -> Path | None:
    """Export full audit.db to archive directory. Returns archive path or None if missing."""
    src = settings.db.resolved_path
    if not src.exists():
        return None

    archive_dir = archive_dir or settings.db.audit_export_dir_path
    archive_dir.mkdir(parents=True, exist_ok=True)

    ts_label = datetime.now().strftime("%Y%m%d_%H%M%S")
    if compress:
        dst = archive_dir / f"audit_db_{ts_label}.db.gz"
        with src.open("rb") as rf, gzip.open(dst, "wb") as wf:
            while True:
                chunk = rf.read(1024 * 1024)
                if not chunk:
                    break
                wf.write(chunk)
    else:
        dst = archive_dir / f"audit_db_{ts_label}.db"
        dst.write_bytes(src.read_bytes())

    return dst


def cleanup_audit_exports(keep_days: int, archive_dir: Path | None = None) -> int:
    """Remove audit DB export files older than keep_days. Returns files removed."""
    if keep_days <= 0:
        return 0

    archive_dir = archive_dir or settings.db.audit_export_dir_path
    if not archive_dir.exists():
        return 0

    cutoff_ts = datetime.now().timestamp() - (int(keep_days) * 86400)
    removed = 0
    for p in archive_dir.glob("audit_db_*.db*"):
        try:
            if p.stat().st_mtime < cutoff_ts:
                p.unlink(missing_ok=True)
                removed += 1
        except Exception:
            logger.warning("Failed to remove old audit export %s", p)
    return removed


async def maybe_export_audit_db(
    interval_hours: int,
    archive_dir: Path | None = None,
    compress: bool = True,
) -> Path | None:
    """Export audit.db no more often than interval_hours. Returns archive path if exported."""
    if interval_hours <= 0:
        return None

    archive_dir = archive_dir or settings.db.audit_export_dir_path
    archive_dir.mkdir(parents=True, exist_ok=True)
    state_path = _export_state_path(archive_dir)

    last_ts = _read_last_export_ts(state_path)
    now_ts = datetime.now().timestamp()
    if last_ts and (now_ts - last_ts) < (int(interval_hours) * 3600):
        return None

    dst = await export_audit_db(archive_dir=archive_dir, compress=compress)
    if dst:
        _write_last_export_ts(state_path, now_ts)
    return dst
