"""
Audit notification service.

Sends admin action notifications to the logging Telegram channel.
Configuration is loaded from settings (BOT_OWNER_ID, BOT_AUDIT_CHANNEL_ID).
"""

from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.types import User

from config.settings import settings

logger = logging.getLogger(__name__)


async def notify_admin_action(bot: Bot, user: User, action: str, details: str) -> None:
    """Audit notifications are disabled.

    Mr. Hat must not post to any group/channel chats.
    """
    return

    text = (
        f"<b>{action}</b>\n"
        f"Кто: {user.full_name} (ID: {user.id})\n"
        f"{details}"
    )
    try:
        await bot.send_message(channel_id, text, parse_mode="HTML")
    except Exception:
        logger.exception("Failed to send audit notification to channel %s", channel_id)


async def notify_raw(bot: Bot, user_id: int, user_name: str, action_text: str) -> None:
    """Raw audit logs are disabled (no group/channel output)."""
    return

    text = (
        f"<b>Действие пользователя</b>\n"
        f"Кто: {user_name} (ID: {user_id})\n"
        f"{action_text}"
    )
    try:
        await bot.send_message(channel_id, text, parse_mode="HTML")
    except Exception:
        logger.exception("Failed to send raw audit to channel %s", channel_id)


async def notify_action_all(bot: Bot, user_id: int, user_name: str, action_text: str) -> None:
    """Global action logs are disabled (no group/channel output)."""
    return

    text = (
        f"<b>Мистер Шляпа — действие</b>\n"
        f"Кто: {user_name} (ID: {user_id})\n"
        f"{action_text}"
    )
    try:
        await bot.send_message(channel_id, text, parse_mode="HTML")
    except Exception:
        logger.exception("Failed to send action log to channel %s", channel_id)
