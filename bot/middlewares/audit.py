"""
Audit middleware.

Logs all authorized actions to Tegridy Farms channel.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.middlewares.base import BaseEventMiddleware
from bot.services.audit_notifier import notify_action_all

logger = logging.getLogger(__name__)


class AuditMiddleware(BaseEventMiddleware):
    """Send a log entry for every handled message/callback."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        result = await handler(event, data)

        try:
            bot = data.get("bot")
            if bot is None:
                return result

            user_id = self.extract_user_id(event)
            if user_id is None:
                return result

            user_name = self._user_display(event)
            action_text = self._format_action(event)
            await notify_action_all(bot, user_id, user_name, action_text)
        except Exception:
            logger.exception("Failed to send audit action")

        return result

    @staticmethod
    def _user_display(event: TelegramObject) -> str:
        if isinstance(event, Message) and event.from_user:
            return event.from_user.full_name
        if isinstance(event, CallbackQuery) and event.from_user:
            return event.from_user.full_name
        return "Unknown"

    @staticmethod
    def _format_action(event: TelegramObject) -> str:
        if isinstance(event, Message):
            text = event.text or event.caption or "<non-text>"
            return f"Сообщение: {text}"
        if isinstance(event, CallbackQuery):
            data = event.data or "<no-data>"
            msg = event.message
            msg_text = msg.text if msg and msg.text else ""
            tail = f" | msg: {msg_text[:80]}" if msg_text else ""
            return f"Callback: {data}{tail}"
        return "Event"
