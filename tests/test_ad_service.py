"""
Tests for bot.services.ad_service.ADService.

PowerShellRunner is fully mocked -- no AD or PowerShell required.
"""

from __future__ import annotations

import string
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.models.schemas import OperationResult


# Patch settings before importing ad_service
@pytest.fixture(autouse=True)
def _patch_settings():
    ad_mock = MagicMock()
    ad_mock.powershell_path = "powershell.exe"
    ad_mock.operation_timeout = 10
    ad_mock.default_password_length = 16
    ad_mock.force_change_password = True

    settings_mock = MagicMock()
    settings_mock.ad = ad_mock

    with patch("config.settings.settings", settings_mock):
        yield settings_mock


from bot.services.ad_service import ADService, _generate_password
from bot.services.powershell_runner import PowerShellRunner


# ── get_user ──────────────────────────────────────────────────────

class TestGetUser:

    @pytest.mark.asyncio
    async def test_get_user_success(self, sample_ad_user_data: dict) -> None:
        mock_runner = AsyncMock(spec=PowerShellRunner)
        mock_runner.run_script.return_value = OperationResult(
            success=True,
            data=sample_ad_user_data,
        )

        service = ADService(runner=mock_runner)
        user, error = await service.get_user("jdoe")

        assert error is None
        assert user is not None
        assert user.sam_account_name == "jdoe"
        assert user.name == "John Doe"
        assert user.enabled is True

        mock_runner.run_script.assert_called_once_with(
            "get_user.ps1", {"Username": "jdoe"},
        )

    @pytest.mark.asyncio
    async def test_get_user_not_found(self) -> None:
        mock_runner = AsyncMock(spec=PowerShellRunner)
        mock_runner.run_script.return_value = OperationResult(
            success=False,
            data=None,
            error="User not found",
        )

        service = ADService(runner=mock_runner)
        user, error = await service.get_user("nonexistent")

        assert user is None
        assert error == "User not found"


# ── create_user ───────────────────────────────────────────────────

class TestCreateUser:

    @pytest.mark.asyncio
    async def test_create_user_password_not_in_result(self) -> None:
        """
        After successful creation, any password keys in result.data
        must be removed to prevent accidental logging/exposure.
        """
        mock_runner = AsyncMock(spec=PowerShellRunner)
        mock_runner.run_script.return_value = OperationResult(
            success=True,
            data={
                "SamAccountName": "newuser",
                "GeneratedPassword": "ShouldBeRemoved!1",
                "Password": "AlsoRemoved!2",
            },
        )

        service = ADService(runner=mock_runner)
        result, password = await service.create_user(
            username="newuser",
            first_name="New",
            last_name="User",
            ou_path="OU=Users,DC=test,DC=local",
            password="ExplicitPass1!",
        )

        assert result.success is True
        # Password fields must be stripped from result data
        assert "GeneratedPassword" not in result.data
        assert "Password" not in result.data
        assert result.data["SamAccountName"] == "newuser"
        # The password is returned as second element of tuple
        assert password == "ExplicitPass1!"


# ── reset_password ────────────────────────────────────────────────

class TestResetPassword:

    @pytest.mark.asyncio
    async def test_reset_password_returns_tuple(self) -> None:
        mock_runner = AsyncMock(spec=PowerShellRunner)
        mock_runner.run_script.return_value = OperationResult(
            success=True,
            data={"SamAccountName": "jdoe", "NewPassword": "leak"},
        )

        service = ADService(runner=mock_runner)
        result, password = await service.reset_password("jdoe", "NewPass123!")

        assert isinstance(result, OperationResult)
        assert isinstance(password, str)
        assert result.success is True
        # NewPassword must be removed from data
        assert "NewPassword" not in result.data
        assert password == "NewPass123!"


# ── _generate_password ────────────────────────────────────────────

class TestGeneratePassword:

    def test_generate_password_complexity(self) -> None:
        """Generated password must satisfy AD complexity requirements."""
        for _ in range(50):  # run multiple times -- randomised output
            pw = _generate_password(16)

            assert len(pw) == 16
            assert any(c.isupper() for c in pw), "must contain uppercase"
            assert any(c.islower() for c in pw), "must contain lowercase"
            assert any(c.isdigit() for c in pw), "must contain digit"
            assert any(c in "!@#$%^&*" for c in pw), "must contain special char"

    def test_generate_password_custom_length(self) -> None:
        pw = _generate_password(24)
        assert len(pw) == 24

    def test_generate_password_all_chars_from_expected_alphabet(self) -> None:
        alphabet = set(string.ascii_letters + string.digits + "!@#$%^&*")
        for _ in range(20):
            pw = _generate_password(16)
            assert set(pw).issubset(alphabet)
