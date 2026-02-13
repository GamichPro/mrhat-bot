"""
Tests for bot.services.powershell_runner.PowerShellRunner.

All tests run WITHOUT PowerShell installed -- subprocess calls are mocked.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.models.schemas import OperationResult


# We need to patch settings before importing PowerShellRunner so that
# the module-level `settings` reference is safe even without .env file.

@pytest.fixture(autouse=True)
def _patch_settings():
    """Patch settings singleton to avoid needing a real .env."""
    ad_mock = MagicMock()
    ad_mock.powershell_path = "powershell.exe"
    ad_mock.operation_timeout = 10
    ad_mock.default_password_length = 16

    settings_mock = MagicMock()
    settings_mock.ad = ad_mock

    with patch("config.settings.settings", settings_mock):
        yield settings_mock


# Import after patching
from bot.services.powershell_runner import PowerShellRunner


# ── _validate_param ───────────────────────────────────────────────

class TestValidateParam:

    def setup_method(self) -> None:
        self.runner = PowerShellRunner(
            powershell_path="powershell.exe",
            scripts_dir=Path("C:/fake/scripts"),
            timeout=10,
        )

    def test_validate_param_safe_username(self) -> None:
        """Valid usernames must pass without exception."""
        self.runner._validate_param("Username", "jdoe")
        self.runner._validate_param("Username", "j.doe-01")
        self.runner._validate_param("Username", "A_b")

    @pytest.mark.parametrize("value", [
        "'; DROP TABLE users; --",
        "| rm -rf /",
        "`whoami`",
        "$(calc)",
        "user & net user",
    ])
    def test_validate_param_injection_attempt(self, value: str) -> None:
        """Dangerous shell metacharacters must be rejected."""
        with pytest.raises(ValueError):
            self.runner._validate_param("Username", value)

    def test_validate_param_too_long(self) -> None:
        with pytest.raises(ValueError, match="exceeds max length"):
            self.runner._validate_param("Username", "x" * 1001)

    def test_validate_param_invalid_type(self) -> None:
        with pytest.raises(ValueError, match="Invalid type"):
            self.runner._validate_param("Username", ["not", "a", "string"])


# ── _build_command ────────────────────────────────────────────────

class TestBuildCommand:

    def test_build_command(self) -> None:
        runner = PowerShellRunner(
            powershell_path="powershell.exe",
            scripts_dir=Path("C:/scripts"),
            timeout=10,
        )
        script_path = Path("C:/scripts/get_user.ps1")
        cmd = runner._build_command(script_path, {"Username": "jdoe"})

        assert cmd[0] == "powershell.exe"
        assert "-NoProfile" in cmd
        assert "-NonInteractive" in cmd
        assert "-ExecutionPolicy" in cmd
        assert "Bypass" in cmd
        assert "-Command" in cmd
        assert any(str(script_path) in part for part in cmd)
        assert any("-Username" in part for part in cmd)
        assert any("jdoe" in part for part in cmd)

    def test_build_command_no_params(self) -> None:
        runner = PowerShellRunner(
            powershell_path="powershell.exe",
            scripts_dir=Path("C:/scripts"),
            timeout=10,
        )
        script_path = Path("C:/scripts/test.ps1")
        cmd = runner._build_command(script_path, None)
        assert "-Command" in cmd
        assert any(str(script_path) in part for part in cmd)


# ── _parse_output ─────────────────────────────────────────────────

class TestParseOutput:

    def test_parse_output_success(self) -> None:
        stdout = json.dumps({
            "success": True,
            "data": {"SamAccountName": "jdoe", "Enabled": True},
            "error": None,
        })
        result = PowerShellRunner._parse_output((stdout, "", 0))

        assert result.success is True
        assert result.data["SamAccountName"] == "jdoe"
        assert result.error is None

    def test_parse_output_failure(self) -> None:
        stdout = json.dumps({
            "success": False,
            "data": None,
            "error": "User not found",
        })
        result = PowerShellRunner._parse_output((stdout, "", 1))

        assert result.success is False
        assert result.error == "User not found"

    def test_parse_output_invalid_json(self) -> None:
        result = PowerShellRunner._parse_output(("NOT JSON {{", "", 1))
        assert result.success is False
        assert "Invalid response" in result.error

    def test_parse_output_empty(self) -> None:
        result = PowerShellRunner._parse_output(("", "", 1))
        assert result.success is False
        assert "contact administrator" in result.error


# ── _mask_sensitive_params ────────────────────────────────────────

class TestMaskSensitiveParams:

    def test_mask_sensitive_params(self) -> None:
        params = {
            "Username": "jdoe",
            "Password": "SuperSecret123!",
            "NewPassword": "AnotherSecret!",
            "OUPath": "OU=Users,DC=test,DC=local",
        }
        masked = PowerShellRunner._mask_sensitive_params(params)

        assert masked["Username"] == "jdoe"
        assert masked["Password"] == "***MASKED***"
        assert masked["NewPassword"] == "***MASKED***"
        assert masked["OUPath"] == "OU=Users,DC=test,DC=local"


# ── run_script ────────────────────────────────────────────────────

class TestRunScript:

    @pytest.mark.asyncio
    async def test_run_script_not_found(self) -> None:
        """If script file does not exist, return error result without executing."""
        runner = PowerShellRunner(
            powershell_path="powershell.exe",
            scripts_dir=Path("C:/nonexistent"),
            timeout=10,
        )
        result = await runner.run_script("missing.ps1", {"Username": "jdoe"})

        assert result.success is False
        assert "not found" in result.error.lower()

    @pytest.mark.asyncio
    async def test_run_script_validation_failure(self) -> None:
        """
        If parameters fail validation, the script must NOT be executed.
        We mock _execute to verify it was never called.
        """
        runner = PowerShellRunner(
            powershell_path="powershell.exe",
            scripts_dir=Path("C:/fake/scripts"),
            timeout=10,
        )
        # Make script_path.exists() return True
        with patch.object(Path, "exists", return_value=True):
            runner._execute = AsyncMock()

            result = await runner.run_script(
                "get_user.ps1",
                {"Username": "'; DROP TABLE --"},
            )

            assert result.success is False
            assert "Invalid parameters" in result.error
            runner._execute.assert_not_called()
