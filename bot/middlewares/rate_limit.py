"""
Rate limiting middleware.

Blocks users who exceed the configured request limit within a time window.
Superadmins can have a higher limit configured separately.
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config.settings import settings

# user_id -> list of request timestamps
_requests: dict[int, list[float]] = defaultdict(list)


class RateLimitMiddleware(BaseMiddleware):
    """
    Middleware that limits request frequency per user.

    Configuration via settings:
        - settings.bot.rate_limit_requests: max requests per window (default 15)
        - settings.bot.rate_limit_window: window in seconds (default 60)
    """

    def __init__(
        self,
        max_requests: int | None = None,
        window_seconds: int | None = None,
    ) -> None:
        self.max_requests = max_requests or getattr(settings.bot, "rate_limit_requests", 15)
        self.window_seconds = window_seconds or getattr(settings.bot, "rate_limit_window", 60)

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user_id = self._extract_user_id(event)
        if user_id is None:
            return await handler(event, data)

        # Superadmins get double the limit
        max_req = self.max_requests
        if settings.is_superadmin(user_id):
            max_req = self.max_requests * 2

        now = time.time()

        # Clean up old timestamps outside the window
        _requests[user_id] = [
            ts for ts in _requests[user_id]
            if now - ts < self.window_seconds
        ]

        if len(_requests[user_id]) >= max_req:
            await self._reject(event)
            return None

        _requests[user_id].append(now)
        return await handler(event, data)

    @staticmethod
    def _extract_user_id(event: TelegramObject) -> int | None:
        if isinstance(event, Message) and event.from_user:
            return event.from_user.id
        if isinstance(event, CallbackQuery) and event.from_user:
            return event.from_user.id
        return None

    async def _reject(self, event: TelegramObject) -> None:
        text = f"Слишком много запросов. Подождите {self.window_seconds} секунд."
        if isinstance(event, Message):
            await event.answer(text)
        elif isinstance(event, CallbackQuery):
            await event.answer(text, show_alert=True)


def clear_rate_limits(user_id: int | None = None) -> None:
    """Clear rate limit history for a user or all users."""
    if user_id is not None:
        _requests.pop(user_id, None)
    else:
        _requests.clear()
