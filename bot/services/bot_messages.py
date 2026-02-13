"""
Track bot-sent messages for safe purge (bot-only deletions).
"""

from __future__ import annotations

import logging
from datetime import datetime

import aiosqlite

from config.settings import settings

logger = logging.getLogger(__name__)

_initialized = False


async def _ensure_table() -> None:
    global _initialized
    if _initialized:
        return

    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                UNIQUE(chat_id, message_id)
            )
            """
        )
        await db.execute("CREATE INDEX IF NOT EXISTS idx_botmsg_chat ON bot_messages (chat_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_botmsg_ts ON bot_messages (timestamp)")
        await db.commit()

    _initialized = True


async def log_message(chat_id: int, message_id: int) -> None:
    await _ensure_table()
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO bot_messages (timestamp, chat_id, message_id)
                VALUES (?, ?, ?)
                """,
                (datetime.now().isoformat(timespec="seconds"), chat_id, message_id),
            )
            await db.commit()
    except Exception:
        logger.exception("Failed to log bot message")


async def log_messages(items: list[tuple[int, int]]) -> None:
    if not items:
        return
    await _ensure_table()
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            await db.executemany(
                """
                INSERT OR IGNORE INTO bot_messages (timestamp, chat_id, message_id)
                VALUES (?, ?, ?)
                """,
                [
                    (datetime.now().isoformat(timespec="seconds"), chat_id, message_id)
                    for chat_id, message_id in items
                ],
            )
            await db.commit()
    except Exception:
        logger.exception("Failed to log bot messages")


async def get_recent_message_ids(chat_id: int, limit: int = 500) -> list[int]:
    await _ensure_table()
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            cursor = await db.execute(
                """
                SELECT message_id
                FROM bot_messages
                WHERE chat_id = ?
                ORDER BY message_id DESC
                LIMIT ?
                """,
                (chat_id, limit),
            )
            rows = await cursor.fetchall()
            return [r[0] for r in rows]
    except Exception:
        logger.exception("Failed to read bot messages")
        return []
