"""
Tests for bot.models.schemas -- Pydantic models.
"""

from __future__ import annotations

import pytest

from bot.models.schemas import ADUser, ADGroup, OperationResult, SearchResult


# ── OperationResult ───────────────────────────────────────────────

class TestOperationResult:

    def test_operation_result_success(self) -> None:
        r = OperationResult(success=True, data={"key": "value"})
        assert r.success is True
        assert r.data == {"key": "value"}
        assert r.error is None

    def test_operation_result_failure(self) -> None:
        r = OperationResult(success=False, error="something went wrong")
        assert r.success is False
        assert r.data is None
        assert r.error == "something went wrong"

    def test_operation_result_minimal(self) -> None:
        r = OperationResult(success=True)
        assert r.success is True
        assert r.data is None
        assert r.error is None


# ── ADUser ────────────────────────────────────────────────────────

class TestADUser:

    def test_ad_user_from_powershell_json(self, sample_ad_user_data: dict) -> None:
        """
        PowerShell returns PascalCase keys (aliases).
        model_validate must map them to snake_case fields.
        """
        user = ADUser.model_validate(sample_ad_user_data)

        assert user.name == "John Doe"
        assert user.sam_account_name == "jdoe"
        assert user.email == "jdoe@test.local"
        assert user.enabled is True
        assert user.locked_out is False
        assert user.last_logon_date == "2026-01-15 09:30:00"
        assert user.member_of == ["Domain Users", "IT-Support"]
        assert "DC=test" in user.distinguished_name

    def test_ad_user_minimal(self) -> None:
        """Only required fields: name and SamAccountName."""
        user = ADUser(name="Min User", sam_account_name="minuser")
        assert user.name == "Min User"
        assert user.sam_account_name == "minuser"
        assert user.email is None
        assert user.enabled is None
        assert user.member_of == []

    def test_ad_user_populate_by_name(self) -> None:
        """Fields can be set either by alias (PascalCase) or by name (snake_case)."""
        user = ADUser(
            name="Test",
            SamAccountName="tuser",
            Email="t@test.local",
        )
        assert user.sam_account_name == "tuser"
        assert user.email == "t@test.local"


# ── ADGroup ───────────────────────────────────────────────────────

class TestADGroup:

    def test_ad_group_with_members(self) -> None:
        data = {
            "GroupName": "IT-Team",
            "Description": "IT department",
            "Count": 2,
            "Members": [
                {"name": "Alice", "SamAccountName": "alice", "Enabled": True},
                {"name": "Bob", "SamAccountName": "bob", "Enabled": False},
            ],
        }
        group = ADGroup.model_validate(data)

        assert group.group_name == "IT-Team"
        assert group.description == "IT department"
        assert group.count == 2
        assert len(group.members) == 2
        assert group.members[0].sam_account_name == "alice"
        assert group.members[1].enabled is False


# ── SearchResult ──────────────────────────────────────────────────

class TestSearchResult:

    def test_search_result(self) -> None:
        data = {
            "Count": 2,
            "Users": [
                {"name": "User One", "SamAccountName": "user1", "Enabled": True},
                {"name": "User Two", "SamAccountName": "user2", "Enabled": False},
            ],
        }
        sr = SearchResult.model_validate(data)

        assert sr.count == 2
        assert len(sr.users) == 2
        assert sr.users[0].sam_account_name == "user1"
        assert sr.users[1].name == "User Two"

    def test_search_result_empty(self) -> None:
        sr = SearchResult.model_validate({"Count": 0, "Users": []})
        assert sr.count == 0
        assert sr.users == []
