"""
Application-wide constants.

Created as part of Mr. Hat Chronicles refactoring to centralize
magic numbers and configuration values.

Mr. Hat says: "If you're hardcoding numbers in your handlers,
you're gonna have a bad time."
"""

from __future__ import annotations


# ── Pagination constants ────────────────────────────────────────

class Pagination:
    """Items per page for various list views."""
    
    SERVERS = 8
    """Number of servers shown per page in /servers command."""
    
    EVENTS = 10
    """Number of events shown per page in server event viewer."""
    
    USERS = 15
    """Number of connected users shown per page on server."""
    
    SEARCH_RESULTS = 30
    """Number of users shown in search results."""
    
    GROUP_MEMBERS = 50
    """Number of group members shown before truncation."""
    
    FAVORITES = 20
    """Maximum number of favorites to display."""


# ── Cache TTL ───────────────────────────────────────────────────

class CacheTTL:
    """Time-to-live values for cached data (in seconds)."""
    
    USER_INFO = 300  # 5 minutes
    """How long to cache AD user information."""
    
    GROUP_LIST = 600  # 10 minutes
    """How long to cache group listings."""
    
    SERVER_LIST = 180  # 3 minutes
    """How long to cache server list."""
    
    INLINE_QUERY = 60  # 1 minute
    """Cache duration for inline query results."""


# ── Limits ──────────────────────────────────────────────────────

class Limits:
    """Various application limits."""
    
    MAX_USERNAME_LENGTH = 20
    """Maximum length for AD username."""
    
    MAX_GROUP_NAME_LENGTH = 256
    """Maximum length for AD group name."""
    
    MAX_DESCRIPTION_LENGTH = 1024
    """Maximum length for user/group description."""
    
    MAX_REMOTE_COMMAND_LENGTH = 500
    """Maximum length for remote PowerShell command."""
    
    MIN_PASSWORD_LENGTH = 12
    """Minimum length for generated passwords."""
    
    MAX_PASSWORD_LENGTH = 64
    """Maximum length for passwords."""


# ── UI Text ─────────────────────────────────────────────────────

class Messages:
    """Common UI messages."""
    
    ACCESS_DENIED = "Доступ запрещён. У вас нет прав для использования этого бота."
    OPERATION_CANCELLED = "Операция отменена."
    SELECT_DOMAIN_FIRST = "Сначала выберите домен: /domain"
    UNKNOWN_ERROR = "Неизвестная ошибка. Обратитесь к администратору."
