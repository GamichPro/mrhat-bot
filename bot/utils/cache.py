"""
Simple TTL cache for expensive operations.

Usage:
    from bot.utils.cache import cached, invalidate_cache

    @cached(ttl_seconds=300)
    async def get_all_groups():
        ...

    # Invalidate specific cache
    invalidate_cache("get_all_groups")

    # Invalidate all cache
    invalidate_cache()
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from functools import wraps
from typing import Any, Callable, TypeVar

from config.settings import settings

logger = logging.getLogger(__name__)

# Cache storage: key -> (value, expiration_timestamp)
_cache: dict[str, tuple[Any, float]] = {}
_cache_lock = asyncio.Lock()

T = TypeVar("T")


def _make_cache_key(func_name: str, args: tuple, kwargs: dict) -> str:
    """Create a cache key from function name and arguments."""
    # Convert args and kwargs to a hashable string
    key_parts = [func_name]

    # Skip "self" for bound methods to avoid per-instance cache keys
    if args and hasattr(args[0], "__dict__"):
        args = args[1:]

    for arg in args:
        key_parts.append(str(arg))
    for k, v in sorted(kwargs.items()):
        key_parts.append(f"{k}={v}")
    key_str = ":".join(key_parts)
    # Hash long keys to prevent memory issues
    if len(key_str) > 200:
        return f"{func_name}:{hashlib.md5(key_str.encode()).hexdigest()}"
    return key_str


def cached(ttl_seconds: int | None = None):
    """
    Decorator for caching async function results.

    Args:
        ttl_seconds: Cache TTL in seconds. If None, uses settings.redis.cache_ttl.
    """
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(func)
        async def wrapper(*args, **kwargs) -> Any:
            ttl = ttl_seconds if ttl_seconds is not None else settings.redis.cache_ttl
            if ttl <= 0:
                # Caching disabled
                return await func(*args, **kwargs)

            func_id = f"{func.__module__}.{func.__qualname__}"
            key = _make_cache_key(func_id, args, kwargs)

            async with _cache_lock:
                if key in _cache:
                    value, expires = _cache[key]
                    if time.time() < expires:
                        logger.debug("Cache hit: %s", key)
                        return value
                    else:
                        # Expired, remove
                        del _cache[key]

            # Cache miss, call function
            logger.debug("Cache miss: %s", key)
            result = await func(*args, **kwargs)

            async with _cache_lock:
                _cache[key] = (result, time.time() + ttl)

            return result
        return wrapper
    return decorator


async def invalidate_cache(pattern: str = "") -> int:
    """
    Invalidate cache entries matching the pattern.

    Args:
        pattern: If empty, clears all cache. Otherwise, clears entries
                 where the key contains the pattern.

    Returns:
        Number of entries invalidated.
    """
    async with _cache_lock:
        if not pattern:
            count = len(_cache)
            _cache.clear()
            logger.debug("Invalidated all %d cache entries", count)
            return count

        keys_to_delete = [k for k in _cache if pattern in k]
        for key in keys_to_delete:
            del _cache[key]
        logger.debug("Invalidated %d cache entries matching '%s'", len(keys_to_delete), pattern)
        return len(keys_to_delete)


def get_cache_stats() -> dict[str, Any]:
    """Get cache statistics."""
    now = time.time()
    total = len(_cache)
    expired = sum(1 for _, (_, exp) in _cache.items() if exp < now)
    return {
        "total_entries": total,
        "expired_entries": expired,
        "active_entries": total - expired,
    }


async def cleanup_expired() -> int:
    """Remove expired cache entries. Returns count of removed entries."""
    async with _cache_lock:
        now = time.time()
        expired_keys = [k for k, (_, exp) in _cache.items() if exp < now]
        for key in expired_keys:
            del _cache[key]
        return len(expired_keys)
