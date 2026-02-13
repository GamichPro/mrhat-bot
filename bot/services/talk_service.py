"""Talk service: random jokes/facts generator and periodic broadcaster."""

from __future__ import annotations

import asyncio
import logging
import random
from pathlib import Path
from typing import List

from aiogram import Bot

from config.settings import BASE_DIR, settings

logger = logging.getLogger(__name__)

_TALK_CACHE: List[str] | None = None
_TALK_PATH = BASE_DIR / "data" / "talk_lines.txt"


def _load_lines() -> List[str]:
    global _TALK_CACHE
    if _TALK_CACHE is not None:
        return _TALK_CACHE

    lines: List[str] = []
    if _TALK_PATH.exists():
        try:
            raw = _TALK_PATH.read_text(encoding="utf-8")
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        except Exception as exc:
            logger.warning("Failed to load talk lines: %s", exc)

    if not lines:
        lines = [
            "Мистер Шляпа: я сегодня в режиме ‘минимум паники, максимум сарказма’.",
            "Мистер Шляпа: ферма Надёжности не спит. Иногда просто притворяется.",
        ]

    _TALK_CACHE = lines
    return lines


def get_random_line() -> str:
    lines = _load_lines()
    return random.choice(lines)


async def run_periodic_talk(bot: Bot) -> None:
    """Post a random line to Tegridy Farms channel every 2–3 hours (randomized)."""
    channel_id = settings.bot.tegridy_farms_channel_id
    if channel_id == 0:
        logger.info("Tegridy Farms channel ID not set; periodic talk disabled.")
        return

    while True:
        # Random delay between 2 and 3 hours
        delay = random.randint(2 * 60 * 60, 3 * 60 * 60)
        await asyncio.sleep(delay)
        try:
            line = get_random_line()
            await bot.send_message(channel_id, line)
        except Exception as exc:
            logger.warning("Failed to post talk line: %s", exc)
