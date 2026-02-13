"""
Application settings loaded from environment variables.

Uses pydantic-settings to validate and parse .env file.
All secrets (bot token, AD credentials) come from environment
and are never hardcoded.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import FrozenSet

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# ── Project paths ────────────────────────────────────────────────

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
DB_DIR = BASE_DIR / "data"


# ── Role model ───────────────────────────────────────────────────

class UserRole(str, Enum):
    """Access roles from least to most privileged."""

    OPERATOR = "operator"      # read-only: search, info
    ADMIN = "admin"            # operator + reset password, lock/unlock
    SUPERADMIN = "superadmin"  # admin + create users, manage groups


# ── Settings ─────────────────────────────────────────────────────

class BotSettings(BaseSettings):
    """Telegram bot configuration."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="BOT_",
        extra="ignore",
        populate_by_name=True,
    )

    token: str = Field(..., description="Telegram Bot API token from @BotFather")

    # Owner and audit settings (moved from hardcoded values)
    owner_id: int = Field(0, description="Bot owner Telegram ID (skips audit logging)")
    audit_channel_id: int = Field(0, description="Telegram channel ID for audit logs")
    tegridy_farms_channel_id: int = Field(
        0,
        description="Telegram channel ID for periodic Mr Hat talk posts (0 = disabled)",
    )

    # Dashboard group topic (for pinned GLPI menu in group forum)
    dashboard_chat_id: int = Field(0, description="Telegram chat ID for GLPI dashboard topic (0 = disabled)")
    dashboard_thread_id: int = Field(0, description="Thread ID for GLPI dashboard topic (0 = disabled)")

    # Comma-separated Telegram user IDs who have superadmin role (stored as string)
    superadmin_ids_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_SUPERADMIN_IDS", "superadmin_ids"),
        description="Telegram user IDs with superadmin privileges",
    )
    # Comma-separated Telegram user IDs with admin role
    admin_ids_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_ADMIN_IDS", "admin_ids"),
        description="Telegram user IDs with admin privileges",
    )
    # Comma-separated Telegram user IDs with operator role
    operator_ids_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_OPERATOR_IDS", "operator_ids"),
        description="Telegram user IDs with operator privileges",
    )
    # Comma-separated user IDs for global whitelist (OwnerOnlyMiddleware)
    allowed_user_ids_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_ALLOWED_USER_IDS", "allowed_user_ids"),
        description="Global whitelist of Telegram user IDs",
    )
    # Comma-separated chat IDs where any member can use the bot
    allowed_chat_ids_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_ALLOWED_CHAT_IDS", "allowed_chat_ids"),
        description="Telegram chat IDs where all members are authorized",
    )
    # Comma-separated chat IDs where the bot must ignore all commands/messages
    blocked_chat_ids_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_BLOCKED_CHAT_IDS", "blocked_chat_ids"),
        description="Telegram chat IDs where the bot ignores all commands",
    )
    # Allowed bot-management commands (comma-separated, exact match or prefix with '*')
    allowed_bot_commands_str: str = Field(
        default="",
        validation_alias=AliasChoices("BOT_ALLOWED_BOT_COMMANDS", "allowed_bot_commands"),
        description="Allow-list for run_bot_command (comma-separated, supports '*' suffix as prefix)",
    )
    # Allowed remote console commands (comma-separated, exact match or prefix with '*')
    allowed_remote_commands_str: str = Field(
        default="get-*,whoami,hostname,ipconfig /all,systeminfo,netstat -ano",
        validation_alias=AliasChoices("BOT_ALLOWED_REMOTE_COMMANDS", "allowed_remote_commands"),
        description="Allow-list for WinRM console (comma-separated, supports '*' suffix as prefix)",
    )
    # Comma-separated chat_id:thread_id pairs for topic-restricted access
    allowed_topics: str = Field(
        default="",
        description="Topic-restricted access: chat_id:thread_id pairs, comma-separated",
    )

    # Rate limiting settings
    rate_limit_requests: int = Field(15, ge=1, le=100, description="Max requests per window")
    rate_limit_window: int = Field(60, ge=10, le=600, description="Rate limit window in seconds")

    # Webhook settings (optional, if empty - use polling)
    webhook_url: str = Field("", description="Webhook URL (e.g., https://bot.example.com/webhook)")
    webhook_secret: str = Field("", description="Webhook secret token for verification")
    webhook_host: str = Field("0.0.0.0", description="Host to bind webhook server")
    webhook_port: int = Field(8443, ge=1, le=65535, description="Port for webhook server")

    @staticmethod
    def _parse_ids(value: str) -> frozenset[int]:
        """Parse comma-separated IDs string to frozenset."""
        if not value:
            return frozenset()
        return frozenset(int(x.strip()) for x in value.split(",") if x.strip())

    @property
    def superadmin_ids(self) -> frozenset[int]:
        return self._parse_ids(self.superadmin_ids_str)

    @property
    def admin_ids(self) -> frozenset[int]:
        return self._parse_ids(self.admin_ids_str)

    @property
    def operator_ids(self) -> frozenset[int]:
        return self._parse_ids(self.operator_ids_str)

    @property
    def allowed_user_ids(self) -> frozenset[int]:
        return self._parse_ids(self.allowed_user_ids_str)

    @property
    def allowed_chat_ids(self) -> frozenset[int]:
        return self._parse_ids(self.allowed_chat_ids_str)

    @property
    def blocked_chat_ids(self) -> frozenset[int]:
        return self._parse_ids(self.blocked_chat_ids_str)

    @property
    def allowed_bot_commands(self) -> list[str]:
        if not self.allowed_bot_commands_str:
            return []
        return [s.strip() for s in self.allowed_bot_commands_str.split(",") if s.strip()]

    @property
    def allowed_remote_commands(self) -> list[str]:
        if not self.allowed_remote_commands_str:
            return []
        return [s.strip() for s in self.allowed_remote_commands_str.split(",") if s.strip()]

    @property
    def allowed_topics_set(self) -> frozenset[tuple[int, int]]:
        """Parse 'chat_id:thread_id,...' into a frozenset of (chat_id, thread_id) tuples."""
        if not self.allowed_topics:
            return frozenset()
        pairs = set()
        for item in self.allowed_topics.split(","):
            item = item.strip()
            if ":" in item:
                parts = item.split(":", 1)
                try:
                    pairs.add((int(parts[0]), int(parts[1])))
                except ValueError:
                    continue
        return frozenset(pairs)


class ADSettings(BaseSettings):
    """Active Directory connection parameters."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="AD_",
        extra="ignore",
    )

    domain: str = Field(..., description="AD domain FQDN, e.g. corp.example.com")
    server: str = Field("", description="Preferred domain controller hostname (optional)")
    # Base OU for user operations (e.g. OU=Users,DC=corp,DC=example,DC=com)
    base_ou: str = Field(..., description="Default OU distinguished name for new users")
    # Service account used by PowerShell commands.
    # If empty, the bot runs PS under its own Windows identity.
    service_user: str = Field("", description="AD service account (DOMAIN\\user)")
    service_password: str = Field("", description="AD service account password")

    # PowerShell executable path
    powershell_path: str = Field(
        "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
        description="Full path to powershell.exe",
    )

    # Timeout in seconds for any single AD operation
    operation_timeout: int = Field(30, ge=5, le=300)

    # Timeout specifically for session lookups (can be higher than generic operations)
    sessions_timeout: int = Field(60, ge=5, le=600)

    # Default password policy: generated password length
    default_password_length: int = Field(16, ge=12, le=64)

    # Whether the user must change password at next logon after reset
    force_change_password: bool = Field(True)


class DatabaseSettings(BaseSettings):
    """SQLite database for audit logs and role storage."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="DB_",
        extra="ignore",
    )

    # Path to the SQLite file.  Relative paths resolve from BASE_DIR.
    path: str = Field("data/audit.db", description="SQLite database file path")
    audit_retention_days: int = Field(30, ge=0, le=3650, description="Days to keep audit_log entries (0 = keep forever)")
    audit_export_dir: str = Field("data/audit_archive", description="Directory for audit DB exports")
    audit_export_interval_hours: int = Field(24, ge=1, le=168, description="Min hours between full audit DB exports (0 = disable)")
    audit_export_compress: bool = Field(True, description="Compress audit DB exports with gzip")
    audit_export_keep_days: int = Field(90, ge=0, le=3650, description="Days to keep audit DB exports (0 = keep forever)")
    maintenance_interval_hours: int = Field(168, ge=0, le=8760, description="DB maintenance interval in hours (0 = disable)")
    maintenance_analyze: bool = Field(True, description="Run ANALYZE during maintenance")

    @property
    def resolved_path(self) -> Path:
        p = Path(self.path)
        if not p.is_absolute():
            p = BASE_DIR / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def audit_export_dir_path(self) -> Path:
        p = Path(self.audit_export_dir)
        if not p.is_absolute():
            p = BASE_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p


class LoggingSettings(BaseSettings):
    """Logging configuration."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="LOG_",
        extra="ignore",
    )

    level: str = Field("INFO", description="Root log level")
    format: str = Field(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        description="Log message format",
    )
    file: str = Field("data/bot.log", description="Log file path (relative to BASE_DIR)")
    max_bytes: int = Field(5 * 1024 * 1024, ge=0, description="Max log size before rotation (0 = no rotation)")
    backup_count: int = Field(5, ge=0, description="Number of rotated log files to keep")

    @property
    def resolved_file(self) -> Path:
        p = Path(self.file)
        if not p.is_absolute():
            p = BASE_DIR / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


class GLPISettings(BaseSettings):
    """GLPI knowledge base connection parameters."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="GLPI_",
        extra="ignore",
    )

    url: str = Field("", description="GLPI base URL (e.g. https://glpi.corp.example.com)")
    user: str = Field("", description="GLPI username")
    password: str = Field("", description="GLPI password")
    app_token: str = Field("", description="GLPI API app_token")
    verify_ssl: bool = Field(True, description="Verify SSL certificates for GLPI")


class VCenterSettings(BaseSettings):
    """VMware vCenter connection parameters."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="VCENTER_",
        extra="ignore",
    )

    server: str = Field("", description="vCenter server hostname")
    user: str = Field("", description="vCenter username")
    password: str = Field("", description="vCenter password")


class PrintSettings(BaseSettings):
    """Print server configuration."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="PRINT_",
        extra="ignore",
    )

    servers: str = Field("", description="Comma-separated print servers")
    alert_interval_minutes: int = Field(10, ge=1, le=180, description="Printer alerts poll interval")
    alert_job_threshold: int = Field(10, ge=1, le=500, description="Jobs count threshold for alerts")
    alert_cooldown_minutes: int = Field(60, ge=5, le=720, description="Cooldown between alerts per printer")

    @property
    def servers_list(self) -> list[str]:
        if not self.servers:
            return []
        return [s.strip() for s in self.servers.split(",") if s.strip()]


class NetworkSettings(BaseSettings):
    """Network scanning and alerts configuration."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="NET_",
        extra="ignore",
    )

    alert_interval_minutes: int = Field(30, ge=5, le=720, description="Network alerts poll interval")
    new_hosts_window_minutes: int = Field(30, ge=5, le=1440, description="Window for new host alerts")
    enrich_interval_minutes: int = Field(60, ge=10, le=1440, description="Enrichment refresh interval")
    enrich_batch_limit: int = Field(500, ge=50, le=5000, description="Hosts per enrichment cycle")
    enrich_only_active: bool = Field(True, description="Enrich only active hosts")
    enrich_report_interval_minutes: int = Field(180, ge=30, le=1440, description="Enrichment report interval")


class RedisSettings(BaseSettings):
    """Redis settings for FSM storage and caching."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_prefix="REDIS_",
        extra="ignore",
    )

    url: str = Field("", description="Redis URL (e.g., redis://localhost:6379/0)")
    # Cache TTL defaults
    cache_ttl: int = Field(300, ge=0, le=3600, description="Default cache TTL in seconds")


# ── Multi-domain config ───────────────────────────────────────────


def _load_domains() -> dict[str, dict[str, str]]:
    """Load domain configuration from AD_DOMAINS env var (JSON) or fall back to single-domain from AD settings."""
    import json
    import os

    raw = os.getenv("AD_DOMAINS", "").strip()
    if raw:
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            pass

    # Fall back: build single-domain entry from AD_DOMAIN + AD_BASE_OU
    domain = os.getenv("AD_DOMAIN", "")
    base_ou = os.getenv("AD_BASE_OU", "")
    if domain:
        label = domain.split(".")[0].upper()
        return {domain: {"label": label, "base_ou": base_ou or f"DC={',DC='.join(domain.split('.'))}"}}

    return {"corp.example.com": {"label": "Corp", "base_ou": "DC=corp,DC=example,DC=com"}}


DOMAINS: dict[str, dict[str, str]] = _load_domains()


# ── Aggregate config ─────────────────────────────────────────────

class Settings:
    """
    Top-level settings container.

    Usage::

        from config.settings import settings
        print(settings.bot.token)
        print(settings.ad.domain)
    """

    def __init__(self) -> None:
        self.bot = BotSettings()
        self.ad = ADSettings()
        self.glpi = GLPISettings()
        self.vcenter = VCenterSettings()
        self.print = PrintSettings()
        self.net = NetworkSettings()
        self.redis = RedisSettings()
        self.db = DatabaseSettings()
        self.log = LoggingSettings()

    # Convenience helpers ─────────────────────────────────────────

    def is_superadmin(self, telegram_id: int) -> bool:
        return telegram_id in self.bot.superadmin_ids

    def is_admin(self, telegram_id: int) -> bool:
        return telegram_id in self.bot.admin_ids or self.is_superadmin(telegram_id)

    def is_operator(self, telegram_id: int) -> bool:
        return (
            telegram_id in self.bot.operator_ids
            or telegram_id in self.bot.admin_ids
            or self.is_superadmin(telegram_id)
        )

    def is_owner(self, telegram_id: int) -> bool:
        return telegram_id == self.bot.owner_id

    def is_allowed_user(self, telegram_id: int) -> bool:
        """Check if user is in the global whitelist or any role list."""
        return (
            telegram_id in self.bot.allowed_user_ids
            or telegram_id in self.bot.operator_ids
            or telegram_id in self.bot.admin_ids
            or self.is_superadmin(telegram_id)
        )


# Singleton -- imported everywhere as `settings`
settings = Settings()
