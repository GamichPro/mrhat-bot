"""SQLite maintenance utilities."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path

from config.settings import BASE_DIR, settings

AUDIT_DB = settings.db.resolved_path
NETWORK_DB = BASE_DIR / "data" / "network_inventory.db"


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-2000")


def configure_sqlite() -> None:
    """Apply PRAGMA settings that persist on the DB file."""
    for db_path in (AUDIT_DB, NETWORK_DB):
        if not Path(db_path).exists():
            continue
        with sqlite3.connect(db_path) as conn:
            _apply_pragmas(conn)


def run_maintenance_once() -> None:
    """Run lightweight maintenance (optimize/analyze)."""
    for db_path in (AUDIT_DB, NETWORK_DB):
        if not Path(db_path).exists():
            continue
        with sqlite3.connect(db_path) as conn:
            _apply_pragmas(conn)
            conn.execute("PRAGMA optimize")
            if settings.db.maintenance_analyze:
                conn.execute("ANALYZE")


async def run_db_maintenance_loop() -> None:
    """Periodic DB maintenance loop."""
    interval_hours = settings.db.maintenance_interval_hours
    if interval_hours <= 0:
        return

    while True:
        run_maintenance_once()
        await asyncio.sleep(int(interval_hours) * 3600)
