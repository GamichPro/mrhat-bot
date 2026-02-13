"""
Telegram Mini App initData validation.

Validates HMAC-SHA256 signature per Telegram docs:
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from urllib.parse import parse_qs, unquote

logger = logging.getLogger(__name__)

# initData is valid for 1 hour
_MAX_AGE_SECONDS = 3600


def validate_init_data(init_data: str, bot_token: str) -> dict | None:
    """
    Validate Telegram WebApp initData string.

    Returns user dict {user_id, first_name, last_name, username} or None if invalid.
    """
    try:
        parsed = parse_qs(init_data, keep_blank_values=True)
        received_hash = parsed.get("hash", [None])[0]
        if not received_hash:
            return None

        # Build data-check-string: sorted key=value pairs excluding 'hash'
        pairs = []
        for part in init_data.split("&"):
            key, _, value = part.partition("=")
            if key != "hash":
                pairs.append(f"{key}={unquote(value)}")
        pairs.sort()
        data_check_string = "\n".join(pairs)

        # HMAC: secret_key = HMAC-SHA256("WebAppData", bot_token)
        secret_key = hmac.new(
            b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
        ).digest()

        # Compare hashes
        computed_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(computed_hash, received_hash):
            logger.warning("initData hash mismatch")
            return None

        # Check auth_date freshness
        auth_date_str = parsed.get("auth_date", ["0"])[0]
        auth_date = int(auth_date_str)
        if time.time() - auth_date > _MAX_AGE_SECONDS:
            logger.warning("initData expired: auth_date=%d", auth_date)
            return None

        # Parse user
        user_raw = parsed.get("user", [None])[0]
        if not user_raw:
            return None

        user = json.loads(unquote(user_raw))
        return {
            "user_id": user["id"],
            "first_name": user.get("first_name", ""),
            "last_name": user.get("last_name", ""),
            "username": user.get("username", ""),
        }

    except Exception:
        logger.exception("initData validation failed")
        return None
