"""
Pydantic models for Active Directory objects and operation results.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator


class ADUser(BaseModel):
    """Represents an Active Directory user account."""

    name: Optional[str] = Field(None, alias="Name", description="Display name")
    sam_account_name: str = Field(..., alias="SamAccountName", description="Logon name")
    email: Optional[str] = Field(None, alias="Email")
    enabled: Optional[bool] = Field(None, alias="Enabled")
    locked_out: Optional[bool] = Field(None, alias="LockedOut")
    last_logon_date: Optional[str] = Field(None, alias="LastLogonDate")
    member_of: list[str] = Field(default_factory=list, alias="MemberOf")
    distinguished_name: Optional[str] = Field(None, alias="DistinguishedName")

    model_config = {"populate_by_name": True, "loc_by_alias": False}

    @model_validator(mode="after")
    def _fill_name(self) -> "ADUser":
        if not self.name:
            self.name = self.sam_account_name or "N/A"
        return self


class ADGroup(BaseModel):
    """Represents an Active Directory group."""

    group_name: str = Field(..., alias="GroupName")
    description: Optional[str] = Field(None, alias="Description")
    members: list[ADUser] = Field(default_factory=list, alias="Members")
    count: int = Field(0, alias="Count")

    model_config = {"populate_by_name": True, "loc_by_alias": False}


class SearchResult(BaseModel):
    """Result of a user search operation."""

    users: list[ADUser] = Field(default_factory=list, alias="Users")
    count: int = Field(0, alias="Count")

    model_config = {"populate_by_name": True, "loc_by_alias": False}


class GPOInfo(BaseModel):
    """Represents a Group Policy Object."""

    display_name: str = Field(..., alias="DisplayName")
    gpo_id: Optional[str] = Field(None, alias="Id")
    gpo_status: Optional[str] = Field(None, alias="GpoStatus")
    creation_time: Optional[str] = Field(None, alias="CreationTime")
    modification_time: Optional[str] = Field(None, alias="ModificationTime")
    description: Optional[str] = Field(None, alias="Description")
    owner: Optional[str] = Field(None, alias="Owner")

    model_config = {"populate_by_name": True, "loc_by_alias": False}


class GPOListResult(BaseModel):
    """Result of GPO listing."""

    gpos: list[GPOInfo] = Field(default_factory=list, alias="GPOs")
    count: int = Field(0, alias="Count")

    model_config = {"populate_by_name": True, "loc_by_alias": False}


class GroupInfo(BaseModel):
    """Represents a security group in a list."""

    name: str = Field(..., alias="Name")
    description: Optional[str] = Field(None, alias="Description")
    member_count: int = Field(0, alias="MemberCount")

    model_config = {"populate_by_name": True, "loc_by_alias": False}


class GroupListResult(BaseModel):
    """Result of group search/listing."""

    groups: list[GroupInfo] = Field(default_factory=list, alias="Groups")
    count: int = Field(0, alias="Count")

    model_config = {"populate_by_name": True, "loc_by_alias": False}


class OperationResult(BaseModel):
    """Universal wrapper for any AD operation result."""

    success: bool
    data: Optional[dict[str, Any]] = None
    error: Optional[str] = None
