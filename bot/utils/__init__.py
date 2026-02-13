"""
Mr. Hat's utility belt.

Helper functions for validation, formatting, caching, and callback parsing.
"""

from bot.utils.helpers import (
    require_domain,
    validate_username,
    validate_group_name,
    validate_ou_path,
    validate_email,
    format_user_info,
    format_group_members,
    format_search_results,
    format_operation_success,
    format_operation_error,
    _esc,
)

from bot.utils.callback_parser import (
    ParsedCallback,
    parse_callback,
    with_parsed_callback,
    callback_action,
)

from bot.utils.cache import (
    cached,
    invalidate_cache,
    get_cache_stats,
    cleanup_expired,
)

__all__ = [
    # Helpers
    "require_domain",
    "validate_username",
    "validate_group_name",
    "validate_ou_path",
    "validate_email",
    "format_user_info",
    "format_group_members",
    "format_search_results",
    "format_operation_success",
    "format_operation_error",
    "_esc",
    # Callback parser
    "ParsedCallback",
    "parse_callback",
    "with_parsed_callback",
    "callback_action",
    # Cache
    "cached",
    "invalidate_cache",
    "get_cache_stats",
    "cleanup_expired",
]
