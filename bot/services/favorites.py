"""
Favorites service for quick access to frequently used AD users.

Stores user favorites in SQLite database alongside audit logs.
Each Telegram user can have their own list of favorite AD usernames.
"""

from __future__ import annotations

import logging
from datetime import datetime

import aiosqlite

from config.settings import settings

logger = logging.getLogger(__name__)

_initialized = False


async def _ensure_table() -> None:
    """Create favorites table if it doesn't exist."""
    global _initialized
    if _initialized:
        return

    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS favorites (
                user_id INTEGER NOT NULL,
                ad_login TEXT NOT NULL,
                label TEXT,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, ad_login)
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_favorites_user_id ON favorites (user_id)
        """)
        await db.commit()

    _initialized = True
    logger.debug("Favorites table initialized")


async def add_favorite(user_id: int, ad_login: str, label: str | None = None) -> bool:
    """
    Add an AD user to favorites.

    Args:
        user_id: Telegram user ID
        ad_login: AD username (sAMAccountName)
        label: Optional display label

    Returns:
        True if added, False if already exists
    """
    await _ensure_table()

    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO favorites (user_id, ad_login, label, added_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, ad_login.lower(), label, datetime.now().isoformat()),
            )
            await db.commit()
            return True
    except Exception as e:
        logger.exception("Failed to add favorite: %s", e)
        return False


async def remove_favorite(user_id: int, ad_login: str) -> bool:
    """
    Remove an AD user from favorites.

    Returns:
        True if removed, False if not found
    """
    await _ensure_table()

    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            cursor = await db.execute(
                "DELETE FROM favorites WHERE user_id = ? AND ad_login = ?",
                (user_id, ad_login.lower()),
            )
            await db.commit()
            return cursor.rowcount > 0
    except Exception as e:
        logger.exception("Failed to remove favorite: %s", e)
        return False


async def get_favorites(user_id: int, limit: int = 20) -> list[dict]:
    """
    Get user's favorites ordered by most recently added.

    Returns:
        List of dicts with 'ad_login', 'label', 'added_at' keys
    """
    await _ensure_table()

    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT ad_login, label, added_at
                FROM favorites
                WHERE user_id = ?
                ORDER BY added_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]
    except Exception as e:
        logger.exception("Failed to get favorites: %s", e)
        return []


async def is_favorite(user_id: int, ad_login: str) -> bool:
    """Check if an AD user is in favorites."""
    await _ensure_table()

    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            cursor = await db.execute(
                "SELECT 1 FROM favorites WHERE user_id = ? AND ad_login = ?",
                (user_id, ad_login.lower()),
            )
            row = await cursor.fetchone()
            return row is not None
    except Exception as e:
        logger.exception("Failed to check favorite: %s", e)
        return False


async def get_favorites_count(user_id: int) -> int:
    """Get count of user's favorites."""
    await _ensure_table()

    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM favorites WHERE user_id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
            return row[0] if row else 0
    except Exception as e:
        logger.exception("Failed to count favorites: %s", e)
        return 0
