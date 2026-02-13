"""
Mr. Hat's middleware collection.

Middleware layers for authentication, rate limiting, and event processing.
"""

from bot.middlewares.base import BaseEventMiddleware
from bot.middlewares.auth import AuthMiddleware, OwnerOnlyMiddleware
from bot.middlewares.rate_limit import RateLimitMiddleware

__all__ = [
    "BaseEventMiddleware",
    "AuthMiddleware",
    "OwnerOnlyMiddleware",
    "RateLimitMiddleware",
]
