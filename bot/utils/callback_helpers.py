"""
Helpers for parsing and validating callback data.

Created as part of Mr. Hat Chronicles refactoring to eliminate
repetitive callback parsing patterns.

Before:
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return
    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин", show_alert=True)
        return

After:
    username = await parse_callback_value(callback, validator=validate_username)
    if not username:
        return
"""

from __future__ import annotations

from typing import Callable, Optional

from aiogram.types import CallbackQuery


class CallbackAction:
    """
    Constants for callback_data actions.
    
    Mr. Hat says: "Magic strings are for magicians, not programmers."
    """
    
    # User management
    RESET_PASSWORD = "resetpw"
    DISABLE_USER = "disable"
    ENABLE_USER = "enable"
    UNLOCK_USER = "unlock"
    REFRESH_USER = "refresh"
    USER_GROUPS = "usergroups"
    ADD_FAVORITE = "addfav"
    REMOVE_FAVORITE = "removefav"
    FAVORITE_INFO = "favinfo"
    FAVORITE_REFRESH = "favrefresh"
    
    # Server management
    SERVER_DETAIL = "srv"
    SERVER_PAGE = "srvp"
    SERVER_USERS = "srvus"
    SERVER_EVENTS = "srvev"
    SERVER_SPOOLER = "srvsp"
    SERVER_SPOOLER_OK = "srvsp_ok"
    SERVER_REBOOT = "srvrb"
    SERVER_REBOOT_OK = "srvrb_ok"
    SERVER_CONSOLE = "srvcon"
    SERVER_DISCONNECT = "srvdc"
    SERVER_DISCONNECT_OK = "srvdc_ok"
    CONSOLE_EXIT = "conexit"
    
    # Generic
    CANCEL = "cancel"
    MENU_MAIN = "menu:main"
    NOOP = "noop"


async def parse_callback_value(
    callback: CallbackQuery,
    *,
    separator: str = ":",
    index: int = 1,
    validator: Optional[Callable[[str], bool]] = None,
    error_message: str = "Ошибка",
    validation_error: str = "Неверный формат",
) -> Optional[str]:
    """
    Parse and validate a value from callback_data.
    
    Args:
        callback: CallbackQuery to parse
        separator: String to split callback_data on (default ":")
        index: Index of the value to extract after splitting (default 1)
        validator: Optional validation function (e.g., validate_username)
        error_message: Message to show if parsing fails
        validation_error: Message to show if validation fails
    
    Returns:
        Extracted and validated value, or None if parsing/validation failed.
        Automatically sends error answer to user.
    
    Example:
        username = await parse_callback_value(
            callback,
            validator=validate_username,
            validation_error="Неверный логин"
        )
        if not username:
            return  # Error was already sent to user
        
        # Continue with valid username
        ...
    """
    parts = (callback.data or "").split(separator)
    
    if len(parts) <= index:
        await callback.answer(error_message, show_alert=True)
        return None
    
    value = parts[index].strip()
    
    if validator and not validator(value):
        await callback.answer(validation_error, show_alert=True)
        return None
    
    return value


def build_callback_data(action: str, *values: str | int) -> str:
    """
    Build callback_data string from action and values.
    
    Args:
        action: Action constant from CallbackAction
        *values: Values to append (will be joined with ":")
    
    Returns:
        Formatted callback_data string
    
    Example:
        >>> build_callback_data(CallbackAction.RESET_PASSWORD, "ivanov.i")
        'resetpw:ivanov.i'
        
        >>> build_callback_data(CallbackAction.SERVER_USERS, srv_hash, 0)
        'srvus:abc12345:0'
    """
    parts = [action] + [str(v) for v in values]
    return ":".join(parts)
