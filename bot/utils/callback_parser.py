"""
Callback data parsing utilities.

Eliminates repetitive callback parsing patterns across handlers.

Mr. Hat says: "Parse once, use everywhere. DRY or die."
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import wraps
from typing import Any, Awaitable, Callable, TypeVar

from aiogram.types import CallbackQuery
from aiogram.fsm.context import FSMContext

from bot.constants import CallbackAction


@dataclass
class ParsedCallback:
    """Result of parsing callback_data."""
    
    action: str
    """The action prefix (e.g., 'resetpw', 'disable')"""
    
    payload: list[str]
    """List of payload parts after the action"""
    
    raw: str
    """Original callback_data string"""
    
    @property
    def first(self) -> str | None:
        """Get first payload part or None."""
        return self.payload[0] if self.payload else None
    
    @property
    def second(self) -> str | None:
        """Get second payload part or None."""
        return self.payload[1] if len(self.payload) > 1 else None
    
    def get(self, index: int, default: str | None = None) -> str | None:
        """Get payload part by index with default."""
        if 0 <= index < len(self.payload):
            return self.payload[index]
        return default


def parse_callback(callback_data: str | None) -> ParsedCallback | None:
    """
    Parse callback_data string into structured format.
    
    Args:
        callback_data: Raw callback data string like "action:part1:part2"
    
    Returns:
        ParsedCallback object or None if data is empty
    
    Example:
        >>> parse_callback("resetpw:ivanov.i")
        ParsedCallback(action='resetpw', payload=['ivanov.i'], raw='resetpw:ivanov.i')
    """
    if not callback_data:
        return None
    
    parts = callback_data.split(":")
    return ParsedCallback(
        action=parts[0],
        payload=parts[1:] if len(parts) > 1 else [],
        raw=callback_data,
    )


# Type for callback handler functions
CallbackHandler = Callable[[CallbackQuery, FSMContext, ParsedCallback], Awaitable[Any]]
SimpleHandler = Callable[[CallbackQuery, FSMContext], Awaitable[Any]]


def with_parsed_callback(
    min_parts: int = 0,
    validator: Callable[[str], bool] | None = None,
    error_message: str = "Ошибка",
):
    """
    Decorator that parses callback_data and validates payload.
    
    Args:
        min_parts: Minimum required payload parts (excluding action)
        validator: Optional function to validate first payload part
        error_message: Message shown on validation failure
    
    Usage:
        @router.callback_query(F.data.startswith("resetpw:"))
        @with_parsed_callback(min_parts=1, validator=validate_username)
        async def handle_reset(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback):
            username = parsed.first
            # ... handle reset
    """
    def decorator(func: CallbackHandler) -> SimpleHandler:
        @wraps(func)
        async def wrapper(callback: CallbackQuery, state: FSMContext) -> Any:
            parsed = parse_callback(callback.data)
            
            if parsed is None:
                await callback.answer(error_message, show_alert=True)
                return
            
            if len(parsed.payload) < min_parts:
                await callback.answer(error_message, show_alert=True)
                return
            
            if validator and parsed.first and not validator(parsed.first):
                await callback.answer("Неверный формат", show_alert=True)
                return
            
            return await func(callback, state, parsed)
        
        return wrapper
    return decorator


def callback_action(action: CallbackAction | str):
    """
    Create a filter pattern for callback_data starting with action.
    
    Usage:
        @router.callback_query(callback_action(CallbackAction.RESET_PASSWORD))
        async def handle_reset(callback: CallbackQuery):
            ...
    """
    prefix = action.value if isinstance(action, CallbackAction) else action
    return lambda c: c.data and c.data.startswith(f"{prefix}:")
