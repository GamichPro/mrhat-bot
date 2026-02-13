"""Network inventory storage (known hosts) using SQLite."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path
from typing import Iterable, List, Tuple

from config.settings import BASE_DIR

DB_PATH = BASE_DIR / "data" / "network_inventory.db"


def _ensure_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS known_hosts (
                host TEXT PRIMARY KEY,
                label TEXT DEFAULT '',
                segment TEXT DEFAULT '',
                excluded INTEGER DEFAULT 0,
                first_seen INTEGER DEFAULT 0,
                last_seen INTEGER DEFAULT 0,
                hostname TEXT DEFAULT '',
                ports TEXT DEFAULT '',
                initial_segment TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS host_port_history (
                host TEXT,
                ports TEXT,
                ts INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS host_tags (
                host TEXT,
                tag TEXT,
                PRIMARY KEY (host, tag)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scan_runs (
                ts INTEGER,
                segment TEXT,
                mode TEXT,
                speed TEXT,
                summary TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS host_enrich (
                host TEXT PRIMARY KEY,
                ad INTEGER DEFAULT 0,
                glpi INTEGER DEFAULT 0,
                vcenter INTEGER DEFAULT 0,
                ts INTEGER DEFAULT 0
            )
            """
        )
        conn.commit()
    _ensure_columns()


def _ensure_columns() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(known_hosts)").fetchall()}
        if "hostname" not in cols:
            conn.execute("ALTER TABLE known_hosts ADD COLUMN hostname TEXT DEFAULT ''")
        if "ports" not in cols:
            conn.execute("ALTER TABLE known_hosts ADD COLUMN ports TEXT DEFAULT ''")
        if "initial_segment" not in cols:
            conn.execute("ALTER TABLE known_hosts ADD COLUMN initial_segment TEXT DEFAULT ''")
        conn.commit()


def _now() -> int:
    return int(time.time())


def _upsert_hosts(hosts: Iterable[str], segment: str) -> None:
    _ensure_db()
    now = _now()
    with sqlite3.connect(DB_PATH) as conn:
        for host in hosts:
            conn.execute(
                """
                INSERT INTO known_hosts(host, segment, first_seen, last_seen, initial_segment)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(host) DO UPDATE SET
                    last_seen=excluded.last_seen,
                    segment=CASE WHEN excluded.segment <> '' THEN excluded.segment ELSE known_hosts.segment END,
                    initial_segment=CASE WHEN known_hosts.initial_segment <> '' THEN known_hosts.initial_segment ELSE excluded.initial_segment END
                """,
                (host, segment, now, now, segment),
            )
        conn.commit()


def _update_ports(host: str, ports: list[str]) -> None:
    _ensure_db()
    new_ports = ",".join(ports)
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT ports FROM known_hosts WHERE host=?", (host,)).fetchone()
        old_ports = row[0] if row and row[0] is not None else ""
        if new_ports != old_ports:
            conn.execute(
                "INSERT INTO host_port_history(host, ports, ts) VALUES(?, ?, ?)",
                (host, new_ports, _now()),
            )
        conn.execute(
            "UPDATE known_hosts SET ports=? WHERE host=?",
            (new_ports, host),
        )
        conn.commit()


def _update_hostname(host: str, hostname: str) -> None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE known_hosts SET hostname=? WHERE host=?",
            (hostname, host),
        )
        conn.commit()


def _list_port_history(host: str, limit: int = 10) -> List[Tuple[str, int]]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT ports, ts FROM host_port_history WHERE host=? ORDER BY ts DESC LIMIT ?",
            (host, limit),
        ).fetchall()
    return rows


def _toggle_tag(host: str, tag: str) -> None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT 1 FROM host_tags WHERE host=? AND tag=?", (host, tag)).fetchone()
        if row:
            conn.execute("DELETE FROM host_tags WHERE host=? AND tag=?", (host, tag))
        else:
            conn.execute("INSERT INTO host_tags(host, tag) VALUES(?, ?)", (host, tag))
        conn.commit()


def _add_tag(host: str, tag: str) -> None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT OR IGNORE INTO host_tags(host, tag) VALUES(?, ?)", (host, tag))
        conn.commit()


def _list_tags(host: str) -> List[str]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT tag FROM host_tags WHERE host=?", (host,)).fetchall()
    return [r[0] for r in rows]


def _add_scan_run(segment: str, mode: str, speed: str, summary: str) -> None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO scan_runs(ts, segment, mode, speed, summary) VALUES(?, ?, ?, ?, ?)",
            (_now(), segment, mode, speed, summary),
        )
        conn.commit()


def _list_scan_runs(limit: int = 5) -> List[Tuple[int, str, str, str, str]]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT ts, segment, mode, speed, summary FROM scan_runs ORDER BY ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return rows


def _list_port_changes(since_ts: int, limit: int = 50) -> List[Tuple[str, str, int]]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT host, ports, ts FROM host_port_history
            WHERE ts >= ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            (since_ts, limit),
        ).fetchall()
    return rows


def _get_host(host: str) -> Tuple[str, str, int, int, int, str, str, str] | None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT host, segment, excluded, first_seen, last_seen, hostname, ports, initial_segment
            FROM known_hosts WHERE host=?
            """,
            (host,),
        ).fetchone()
    return row


def _set_excluded(host: str, excluded: bool) -> None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE known_hosts SET excluded=? WHERE host=?",
            (1 if excluded else 0, host),
        )
        conn.commit()


def _list_hosts(offset: int = 0, limit: int = 50) -> List[Tuple[str, str, int, int, int, str]]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT host, segment, excluded, first_seen, last_seen, hostname
            FROM known_hosts
            ORDER BY last_seen DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
    return rows


def _list_hosts_filtered(
    segment: str | None,
    excluded: int | None,
    tag: str | None,
    offset: int,
    limit: int,
) -> List[Tuple[str, str, int, int, int, str]]:
    _ensure_db()
    where = []
    params: list[object] = []
    if segment:
        where.append("h.segment=?")
        params.append(segment)
    if excluded is not None:
        where.append("h.excluded=?")
        params.append(excluded)
    if tag:
        where.append("t.tag=?")
        params.append(tag)

    clause = ("WHERE " + " AND ".join(where)) if where else ""
    join = "JOIN host_tags t ON t.host = h.host" if tag else ""
    sql = (
        "SELECT h.host, h.segment, h.excluded, h.first_seen, h.last_seen, h.hostname "
        "FROM known_hosts h " + join + " " + clause + " ORDER BY h.last_seen DESC LIMIT ? OFFSET ?"
    )
    params += [limit, offset]
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(sql, params).fetchall()
    return rows


def _count_hosts_filtered(segment: str | None, excluded: int | None, tag: str | None) -> int:
    _ensure_db()
    where = []
    params: list[object] = []
    if segment:
        where.append("h.segment=?")
        params.append(segment)
    if excluded is not None:
        where.append("h.excluded=?")
        params.append(excluded)
    if tag:
        where.append("t.tag=?")
        params.append(tag)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    join = "JOIN host_tags t ON t.host = h.host" if tag else ""
    sql = "SELECT COUNT(*) FROM known_hosts h " + join + " " + clause
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(sql, params).fetchone()
    return int(row[0] if row else 0)


def _list_excluded() -> List[str]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT host FROM known_hosts WHERE excluded=1"
        ).fetchall()
    return [r[0] for r in rows]


def _search_hosts(query: str, limit: int = 30) -> List[Tuple[str, str, int, int, int, str]]:
    _ensure_db()
    q = f"%{query.strip()}%"
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT host, segment, excluded, first_seen, last_seen, hostname
            FROM known_hosts
            WHERE host LIKE ? OR hostname LIKE ?
            ORDER BY last_seen DESC
            LIMIT ?
            """,
            (q, q, limit),
        ).fetchall()
    return rows


def _list_new_hosts(since_ts: int, limit: int = 200) -> List[Tuple[str, str, int]]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT host, segment, first_seen
            FROM known_hosts
            WHERE excluded=0 AND first_seen >= ?
            ORDER BY first_seen DESC
            LIMIT ?
            """,
            (since_ts, limit),
        ).fetchall()
    return rows


def _segment_stats() -> List[Tuple[str, int, int, int]]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT segment,
                   SUM(CASE WHEN excluded=0 THEN 1 ELSE 0 END) AS active,
                   SUM(CASE WHEN excluded=1 THEN 1 ELSE 0 END) AS excluded,
                   COUNT(*) AS total
            FROM known_hosts
            GROUP BY segment
            """
        ).fetchall()
    return rows


def _upsert_enrich(host: str, ad: int, glpi: int, vcenter: int) -> None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO host_enrich(host, ad, glpi, vcenter, ts)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(host) DO UPDATE SET
                ad=excluded.ad,
                glpi=excluded.glpi,
                vcenter=excluded.vcenter,
                ts=excluded.ts
            """,
            (host, ad, glpi, vcenter, _now()),
        )
        conn.commit()


def _get_enrich(host: str) -> Tuple[int, int, int, int] | None:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT ad, glpi, vcenter, ts FROM host_enrich WHERE host=?",
            (host,),
        ).fetchone()
    return row


def _enrich_summary() -> Tuple[int, int, int, int, int]:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*),
                   SUM(CASE WHEN ad=1 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN glpi=1 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN vcenter=1 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN ad=0 AND glpi=0 AND vcenter=0 THEN 1 ELSE 0 END)
            FROM host_enrich
            """
        ).fetchone()
    if not row:
        return (0, 0, 0, 0, 0)
    return row


def _count_hosts() -> int:
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT COUNT(*) FROM known_hosts").fetchone()
    return int(row[0] if row else 0)


async def upsert_hosts(hosts: Iterable[str], segment: str) -> None:
    await asyncio.to_thread(_upsert_hosts, list(hosts), segment)


async def update_ports(host: str, ports: list[str]) -> None:
    await asyncio.to_thread(_update_ports, host, ports)


async def update_hostname(host: str, hostname: str) -> None:
    await asyncio.to_thread(_update_hostname, host, hostname)


async def list_port_history(host: str, limit: int = 10) -> List[Tuple[str, int]]:
    return await asyncio.to_thread(_list_port_history, host, limit)


async def toggle_tag(host: str, tag: str) -> None:
    await asyncio.to_thread(_toggle_tag, host, tag)


async def add_tag(host: str, tag: str) -> None:
    await asyncio.to_thread(_add_tag, host, tag)


async def list_tags(host: str) -> List[str]:
    return await asyncio.to_thread(_list_tags, host)


async def add_scan_run(segment: str, mode: str, speed: str, summary: str) -> None:
    await asyncio.to_thread(_add_scan_run, segment, mode, speed, summary)


async def list_scan_runs(limit: int = 5) -> List[Tuple[int, str, str, str, str]]:
    return await asyncio.to_thread(_list_scan_runs, limit)


async def list_port_changes(since_ts: int, limit: int = 50) -> List[Tuple[str, str, int]]:
    return await asyncio.to_thread(_list_port_changes, since_ts, limit)


async def get_host(host: str) -> Tuple[str, str, int, int, int, str, str] | None:
    return await asyncio.to_thread(_get_host, host)


async def set_excluded(host: str, excluded: bool) -> None:
    await asyncio.to_thread(_set_excluded, host, excluded)


async def list_hosts(offset: int = 0, limit: int = 50) -> List[Tuple[str, str, int, int, int, str]]:
    return await asyncio.to_thread(_list_hosts, offset, limit)


async def list_hosts_filtered(
    segment: str | None,
    excluded: int | None,
    tag: str | None,
    offset: int,
    limit: int,
) -> List[Tuple[str, str, int, int, int, str]]:
    return await asyncio.to_thread(_list_hosts_filtered, segment, excluded, tag, offset, limit)


async def count_hosts_filtered(segment: str | None, excluded: int | None, tag: str | None) -> int:
    return await asyncio.to_thread(_count_hosts_filtered, segment, excluded, tag)


async def list_all_hosts() -> List[Tuple[str, str, int, int, int, str]]:
    return await asyncio.to_thread(_list_hosts, 0, 100000)


async def list_excluded() -> List[str]:
    return await asyncio.to_thread(_list_excluded)


async def search_hosts(query: str, limit: int = 30) -> List[Tuple[str, str, int, int, int, str]]:
    return await asyncio.to_thread(_search_hosts, query, limit)


async def list_new_hosts(since_ts: int, limit: int = 200) -> List[Tuple[str, str, int]]:
    return await asyncio.to_thread(_list_new_hosts, since_ts, limit)


async def segment_stats() -> List[Tuple[str, int, int, int]]:
    return await asyncio.to_thread(_segment_stats)


async def upsert_enrich(host: str, ad: int, glpi: int, vcenter: int) -> None:
    await asyncio.to_thread(_upsert_enrich, host, ad, glpi, vcenter)


async def get_enrich(host: str) -> Tuple[int, int, int, int] | None:
    return await asyncio.to_thread(_get_enrich, host)


async def enrich_summary() -> Tuple[int, int, int, int, int]:
    return await asyncio.to_thread(_enrich_summary)


async def count_hosts() -> int:
    return await asyncio.to_thread(_count_hosts)
