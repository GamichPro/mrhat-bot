"""
Application constants for Mr. Hat bot.

Centralized location for all magic strings, callback prefixes,
and configuration constants.

Мистер Шляпа говорит: "Магические строки — это зло. 
Храни их в одном месте, и они не укусят тебя в задницу."
"""

from enum import Enum


# ═══════════════════════════════════════════════════════════════════
#  Callback Action Prefixes
# ═══════════════════════════════════════════════════════════════════

class CallbackAction(str, Enum):
    """
    Prefixes for callback_data in inline keyboards.
    
    Format: ACTION:payload or ACTION:part1:part2
    """
    
    # User management
    RESET_PASSWORD = "resetpw"
    DISABLE_USER = "disable"
    ENABLE_USER = "enable"
    UNLOCK_USER = "unlock"
    REFRESH_USER = "refresh"
    USER_GROUPS = "usergroups"
    
    # Favorites
    ADD_FAVORITE = "addfav"
    REMOVE_FAVORITE = "removefav"
    FAVORITE_INFO = "favinfo"
    FAVORITE_REFRESH = "favrefresh"
    
    # Add user FSM
    ADDUSER_CONFIRM = "adduser:confirm"
    ADDUSER_CANCEL = "adduser:cancel"
    
    # Server management
    SERVER_DETAIL = "srv"
    SERVER_PAGE = "srvp"
    SERVER_USERS = "srvus"
    SERVER_EVENTS = "srvev"
    SERVER_SPOOLER = "srvsp"
    SERVER_SPOOLER_OK = "srvsp_ok"
    SERVER_CONSOLE = "srvcon"
    SERVER_REBOOT = "srvrb"
    SERVER_REBOOT_OK = "srvrb_ok"
    SERVER_DISCONNECT = "srvdc"
    SERVER_DISCONNECT_OK = "srvdc_ok"
    CONSOLE_EXIT = "conexit"
    
    # Groups
    GROUP_MEMBERS = "grpmem"
    GROUP_PAGE = "grpp"
    
    # VMware
    VM_DETAIL = "vm"
    VM_PAGE = "vmp"
    VM_POWER = "vmpwr"
    
    # General
    CANCEL = "cancel"
    NOOP = "noop"
    MENU_MAIN = "menu:main"
    
    def with_payload(self, *args: str) -> str:
        """Create callback_data with payload parts."""
        parts = [self.value] + list(args)
        return ":".join(parts)
    
    @classmethod
    def parse(cls, callback_data: str) -> tuple["CallbackAction | None", list[str]]:
        """
        Parse callback_data into action and payload parts.
        
        Returns:
            Tuple of (action_enum_or_None, list_of_payload_parts)
        """
        if not callback_data:
            return None, []
        
        parts = callback_data.split(":")
        action_str = parts[0]
        payload = parts[1:] if len(parts) > 1 else []
        
        # Try to find matching enum
        for action in cls:
            if action.value == action_str:
                return action, payload
        
        return None, parts


# ═══════════════════════════════════════════════════════════════════
#  Pagination Constants
# ═══════════════════════════════════════════════════════════════════

class Pagination:
    """Default pagination sizes for different entity types."""
    
    USERS_PER_PAGE = 15
    SERVERS_PER_PAGE = 8
    EVENTS_PER_PAGE = 10
    GROUPS_PER_PAGE = 10
    VMS_PER_PAGE = 10
    SEARCH_RESULTS_MAX = 30
    FAVORITES_MAX = 20


# ═══════════════════════════════════════════════════════════════════
#  Validation Limits
# ═══════════════════════════════════════════════════════════════════

class ValidationLimits:
    """Maximum lengths and limits for input validation."""
    
    USERNAME_MAX_LENGTH = 20
    GROUP_NAME_MAX_LENGTH = 256
    EMAIL_MAX_LENGTH = 254
    OU_PATH_MAX_LENGTH = 2000
    DESCRIPTION_MAX_LENGTH = 1024
    REMOTE_COMMAND_MAX_LENGTH = 500
    FIRST_NAME_MAX_LENGTH = 64
    LAST_NAME_MAX_LENGTH = 64


# ═══════════════════════════════════════════════════════════════════
#  Status Icons
# ═══════════════════════════════════════════════════════════════════

class StatusIcon:
    """Unicode icons for status display."""
    
    ONLINE = "🟢"
    OFFLINE = "🔴"
    ENABLED = "✅"
    DISABLED = "❌"
    LOCKED = "🔒"
    UNLOCKED = "🔓"
    WARNING = "⚠️"
    ERROR = "❗"
    SUCCESS = "✓"
    LOADING = "⏳"
