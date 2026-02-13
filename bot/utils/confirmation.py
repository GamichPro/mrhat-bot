"""
Two-step confirmation with expiring tokens.

Used for dangerous operations like user deletion, password reset, etc.
Tokens are single-use and expire after a configurable TTL.

Usage:
    from bot.utils.confirmation import create_confirmation, verify_confirmation

    # Create a confirmation request
    token = create_confirmation(
        action="delete_user",
        target="ivanov.i",
        user_id=123456789,
        extra_data={"reason": "left company"}
    )

    # In callback handler
    result = verify_confirmation(token, callback.from_user.id)
    if result is None:
        await callback.answer("Token expired or invalid")
        return

    # result.action, result.target, result.extra_data are available
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Default TTL: 60 seconds
DEFAULT_TOKEN_TTL = 60

# Storage: token -> PendingAction
_pending_actions: dict[str, "PendingAction"] = {}


@dataclass
class PendingAction:
    """Represents a pending action awaiting confirmation."""

    action: str  # Action type: "delete_user", "reset_password", etc.
    target: str  # Target identifier: username, group name, etc.
    user_id: int  # Telegram user ID who initiated the action
    expires: float  # Unix timestamp when token expires
    extra_data: dict[str, Any] = field(default_factory=dict)  # Additional context


def create_confirmation(
    action: str,
    target: str,
    user_id: int,
    ttl_seconds: int = DEFAULT_TOKEN_TTL,
    extra_data: dict[str, Any] | None = None,
) -> str:
    """
    Create a confirmation token for a pending action.

    Args:
        action: Type of action (e.g., "delete_user", "reset_password")
        target: Target of the action (e.g., username)
        user_id: Telegram user ID who requested the action
        ttl_seconds: Token lifetime in seconds (default 60)
        extra_data: Additional data to store with the action

    Returns:
        Unique token string (URL-safe, 11 characters)
    """
    # Clean up expired tokens periodically
    _cleanup_expired()

    token = secrets.token_urlsafe(8)  # 11 characters
    _pending_actions[token] = PendingAction(
        action=action,
        target=target,
        user_id=user_id,
        expires=time.time() + ttl_seconds,
        extra_data=extra_data or {},
    )
    logger.debug(
        "Created confirmation token for action=%s target=%s user=%d ttl=%ds",
        action, target, user_id, ttl_seconds
    )
    return token


def verify_confirmation(token: str, user_id: int) -> PendingAction | None:
    """
    Verify and consume a confirmation token.

    This method is single-use: the token is removed after verification.

    Args:
        token: The token to verify
        user_id: Telegram user ID attempting to confirm

    Returns:
        PendingAction if valid, None if invalid/expired/wrong user
    """
    pending = _pending_actions.pop(token, None)

    if pending is None:
        logger.debug("Confirmation token not found: %s", token)
        return None

    if pending.user_id != user_id:
        logger.warning(
            "Confirmation token user mismatch: expected %d, got %d",
            pending.user_id, user_id
        )
        return None

    if time.time() > pending.expires:
        logger.debug("Confirmation token expired: %s", token)
        return None

    logger.debug(
        "Confirmation verified: action=%s target=%s user=%d",
        pending.action, pending.target, user_id
    )
    return pending


def cancel_confirmation(token: str) -> bool:
    """
    Cancel a pending confirmation.

    Returns:
        True if token existed and was removed, False otherwise
    """
    return _pending_actions.pop(token, None) is not None


def get_pending_count() -> int:
    """Get count of pending (possibly expired) confirmations."""
    return len(_pending_actions)


def _cleanup_expired() -> int:
    """Remove expired tokens. Returns count of removed tokens."""
    now = time.time()
    expired = [t for t, p in _pending_actions.items() if p.expires < now]
    for token in expired:
        del _pending_actions[token]
    if expired:
        logger.debug("Cleaned up %d expired confirmation tokens", len(expired))
    return len(expired)
