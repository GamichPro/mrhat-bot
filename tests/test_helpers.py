"""
Tests for bot.utils.helpers -- validation functions and Telegram formatters.
"""

from __future__ import annotations

import pytest

from bot.models.schemas import ADUser, OperationResult
from bot.utils.helpers import (
    _esc,
    format_operation_error,
    format_operation_success,
    format_user_info,
    validate_email,
    validate_group_name,
    validate_ou_path,
    validate_username,
)


# ── validate_username ─────────────────────────────────────────────

class TestValidateUsername:
    """Username must match ^[a-zA-Z0-9._\\-]+$ and be 1..20 chars."""

    @pytest.mark.parametrize("name", [
        "jdoe",
        "j.doe",
        "j-doe",
        "j_doe",
        "a",
        "A1234567890123456789",   # exactly 20 chars
        "Admin01",
    ])
    def test_validate_username_valid(self, name: str) -> None:
        assert validate_username(name) is True

    @pytest.mark.parametrize("name, reason", [
        ("", "empty string"),
        ("A12345678901234567890", "21 chars -- too long"),
        ("user name", "contains space"),
        ("user@name", "contains @"),
        ("user;name", "contains semicolon"),
        ("admin' OR 1=1 --", "SQL injection attempt"),
        ("user|whoami", "pipe injection"),
        ("user`id`", "backtick injection"),
    ])
    def test_validate_username_invalid(self, name: str, reason: str) -> None:
        assert validate_username(name) is False, reason


# ── validate_group_name ───────────────────────────────────────────

class TestValidateGroupName:

    @pytest.mark.parametrize("name", [
        "Domain Users",
        "IT-Support",
        "Group.Name",
        "g",
    ])
    def test_validate_group_name_valid(self, name: str) -> None:
        assert validate_group_name(name) is True

    @pytest.mark.parametrize("name, reason", [
        ("", "empty string"),
        ("A" * 257, "exceeds 256 chars"),
        ("group;drop", "contains semicolon"),
        ("group|cmd", "pipe char"),
        ("group<script>", "HTML injection"),
    ])
    def test_validate_group_name_invalid(self, name: str, reason: str) -> None:
        assert validate_group_name(name) is False, reason


# ── validate_email ────────────────────────────────────────────────

class TestValidateEmail:

    @pytest.mark.parametrize("email", [
        "user@example.com",
        "first.last@corp.test.local",
        "a+b@example.co",
    ])
    def test_validate_email_valid(self, email: str) -> None:
        assert validate_email(email) is True

    def test_validate_email_empty_ok(self) -> None:
        """Empty email is acceptable (field is optional)."""
        assert validate_email("") is True

    @pytest.mark.parametrize("email, reason", [
        ("not-an-email", "no @ sign"),
        ("@example.com", "no local part"),
        ("user@", "no domain"),
        ("user@.com", "domain starts with dot"),
        ("A" * 250 + "@x.co", "exceeds 254 chars"),
    ])
    def test_validate_email_invalid(self, email: str, reason: str) -> None:
        assert validate_email(email) is False, reason


# ── validate_ou_path ──────────────────────────────────────────────

class TestValidateOUPath:

    @pytest.mark.parametrize("path", [
        "OU=Users,DC=test,DC=local",
        "CN=Builtin,DC=corp,DC=example,DC=com",
        "OU=IT,OU=Departments,DC=test,DC=local",
    ])
    def test_validate_ou_path_valid(self, path: str) -> None:
        assert validate_ou_path(path) is True

    @pytest.mark.parametrize("path, reason", [
        ("", "empty string"),
        ("just a string", "no OU/CN prefix"),
        ("DC=test,DC=local", "starts with DC, not OU/CN"),
        ("A" * 2001, "exceeds max length"),
    ])
    def test_validate_ou_path_invalid(self, path: str, reason: str) -> None:
        assert validate_ou_path(path) is False, reason


# ── _esc (HTML escaping) ─────────────────────────────────────────

class TestEscHtml:

    def test_esc_html_special_chars(self) -> None:
        assert _esc("a & b") == "a &amp; b"
        assert _esc("<script>") == "&lt;script&gt;"
        assert _esc("1 > 0 & 2 < 3") == "1 &gt; 0 &amp; 2 &lt; 3"
        assert _esc("plain text") == "plain text"

    def test_esc_empty(self) -> None:
        assert _esc("") == ""


# ── format_user_info ──────────────────────────────────────────────

class TestFormatUserInfo:

    def test_format_user_info(self) -> None:
        user = ADUser(
            name="Test <User>",
            sam_account_name="tuser",
            email="t@test.local",
            enabled=True,
            locked_out=False,
            last_logon_date="2026-01-01",
            member_of=["Group1"],
            distinguished_name="CN=Test,DC=test,DC=local",
        )
        html = format_user_info(user)

        # Name with HTML chars must be escaped
        assert "&lt;User&gt;" in html
        assert "<b>" in html
        assert "<code>tuser</code>" in html
        assert "Активен" in html
        assert "ОК" in html  # lock status
        assert "Group1" in html

    def test_format_user_info_disabled_locked(self) -> None:
        user = ADUser(
            name="Locked User",
            sam_account_name="locked",
            enabled=False,
            locked_out=True,
        )
        html = format_user_info(user)
        assert "Отключён" in html
        assert "ЗАБЛОКИРОВАН" in html


# ── format_operation_success / error ──────────────────────────────

class TestFormatOperation:

    def test_format_operation_success(self) -> None:
        msg = format_operation_success("Password reset")
        assert "<b>Готово:</b>" in msg
        assert "Password reset" in msg

    def test_format_operation_success_with_details(self) -> None:
        msg = format_operation_success("User created", "Login: jdoe")
        assert "Login: jdoe" in msg

    def test_format_operation_error(self) -> None:
        msg = format_operation_error("reset <password>", "internal err")
        # Action must be escaped; internal error must NOT leak
        assert "reset &lt;password&gt;" in msg
        assert "internal err" not in msg
        assert "Обратитесь к администратору" in msg
