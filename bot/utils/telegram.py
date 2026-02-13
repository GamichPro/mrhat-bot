"""Helper utilities for safe Telegram API calls."""

from __future__ import annotations

from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message


def _is_not_modified_error(exc: TelegramBadRequest) -> bool:
    return "message is not modified" in str(exc).lower()


async def safe_edit_text(message: Message, *args: Any, **kwargs: Any) -> None:
    """Edit message text but ignore 'message is not modified' errors."""
    try:
        await message.edit_text(*args, **kwargs)
    except TelegramBadRequest as exc:
        if not _is_not_modified_error(exc):
            raise
