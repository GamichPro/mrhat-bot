"""
Base middleware utilities for extracting data from Telegram events.

Created as part of Mr. Hat Chronicles refactoring to eliminate code duplication.
"""

from __future__ import annotations

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject


class BaseEventMiddleware(BaseMiddleware):
    """
    Base class for middlewares that need to extract data from events.
    
    Provides common methods to extract user_id, chat_id, thread_id, and message
    from both Message and CallbackQuery events.
    
    Instead of duplicating these methods across OwnerOnlyMiddleware and AuthMiddleware,
    they inherit from this base class.
    
    Mr. Hat says: "Don't repeat yourself, kids. That's how bugs multiply."
    """

    @staticmethod
    def extract_user_id(event: TelegramObject) -> int | None:
        """Extract user ID from Message or CallbackQuery event."""
        if isinstance(event, Message) and event.from_user:
            return event.from_user.id
        if isinstance(event, CallbackQuery) and event.from_user:
            return event.from_user.id
        return None

    @staticmethod
    def extract_chat_id(event: TelegramObject) -> int | None:
        """Extract chat ID from Message or CallbackQuery event."""
        if isinstance(event, Message) and event.chat:
            return event.chat.id
        if isinstance(event, CallbackQuery) and event.message and event.message.chat:
            return event.message.chat.id
        return None

    @staticmethod
    def extract_thread_id(event: TelegramObject) -> int | None:
        """Extract message thread ID (for forum topics) from event."""
        if isinstance(event, Message):
            return event.message_thread_id
        if isinstance(event, CallbackQuery) and event.message:
            return event.message.message_thread_id  # type: ignore[union-attr]
        return None

    @staticmethod
    def extract_message(event: TelegramObject) -> Message | None:
        """Extract Message object from event (works for both Message and CallbackQuery)."""
        if isinstance(event, Message):
            return event
        if isinstance(event, CallbackQuery) and event.message:
            return event.message  # type: ignore[return-value]
        return None
