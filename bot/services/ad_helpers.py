"""
Shared helper utilities for AD-related services.

Keeps common logic out of the main ADService class to simplify
future decomposition into smaller services.
"""

from __future__ import annotations

import secrets
import string
from typing import Any

from config.settings import settings
from bot.utils.cache import invalidate_cache


async def _invalidate_ad_cache() -> None:
    """Invalidate cached AD read operations."""
    await invalidate_cache("bot.services.ad_service.ADService.")


def _generate_password(length: int | None = None) -> str:
    """Generate a random password that satisfies typical AD complexity rules."""
    length = length or settings.ad.default_password_length
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        has_upper = any(c.isupper() for c in password)
        has_lower = any(c.islower() for c in password)
        has_digit = any(c.isdigit() for c in password)
        has_special = any(c in "!@#$%^&*" for c in password)
        if has_upper and has_lower and has_digit and has_special:
            return password


def _with_server(params: dict[str, Any], server: str | None) -> dict[str, Any]:
    """Add Server key to params dict if server is provided."""
    if server:
        params["Server"] = server
    return params
