"""
Pytest fixtures for AD Bot test suite.

All fixtures are designed to work WITHOUT Active Directory or PowerShell.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from bot.models.schemas import OperationResult


# ---------------------------------------------------------------------------
# Settings mock -- prevents real .env from being loaded
# ---------------------------------------------------------------------------

@pytest.fixture()
def mock_settings():
    """
    Return a mock Settings object with safe defaults.
    Patches the singleton so that any code importing `settings` gets the mock.
    """
    ad_mock = MagicMock()
    ad_mock.powershell_path = "powershell.exe"
    ad_mock.operation_timeout = 10
    ad_mock.default_password_length = 16
    ad_mock.force_change_password = True
    ad_mock.domain = "test.local"
    ad_mock.base_ou = "OU=Users,DC=test,DC=local"

    bot_mock = MagicMock()
    bot_mock.token = "0000000000:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    bot_mock.superadmin_ids = frozenset({111111111})

    settings_mock = MagicMock()
    settings_mock.ad = ad_mock
    settings_mock.bot = bot_mock
    settings_mock.is_superadmin = lambda uid: uid in bot_mock.superadmin_ids

    with patch("config.settings.settings", settings_mock):
        yield settings_mock


# ---------------------------------------------------------------------------
# Sample data -- mirrors JSON returned by PowerShell scripts
# ---------------------------------------------------------------------------

@pytest.fixture()
def sample_ad_user_data() -> dict:
    """Dict that mimics what PowerShell get_user.ps1 returns inside 'data'."""
    return {
        "name": "John Doe",
        "SamAccountName": "jdoe",
        "Email": "jdoe@test.local",
        "Enabled": True,
        "LockedOut": False,
        "LastLogonDate": "2026-01-15 09:30:00",
        "MemberOf": ["Domain Users", "IT-Support"],
        "DistinguishedName": "CN=John Doe,OU=Users,DC=test,DC=local",
    }


@pytest.fixture()
def sample_operation_result() -> OperationResult:
    """A successful OperationResult with user data."""
    return OperationResult(
        success=True,
        data={
            "name": "John Doe",
            "SamAccountName": "jdoe",
            "Email": "jdoe@test.local",
            "Enabled": True,
            "LockedOut": False,
            "LastLogonDate": "2026-01-15 09:30:00",
            "MemberOf": ["Domain Users"],
            "DistinguishedName": "CN=John Doe,OU=Users,DC=test,DC=local",
        },
        error=None,
    )
