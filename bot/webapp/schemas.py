"""Pydantic schemas for WebApp API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class CreateTicketRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    content: str = Field(default="", max_length=10000)
    priority: int = Field(default=3, ge=1, le=6)
    urgency: int = Field(default=3, ge=1, le=5)
    assignee: str = Field(default="")
    notify_all: bool = Field(default=False)


class AssignTicketRequest(BaseModel):
    assignee: str = Field(..., min_length=1)
    notify_dm: bool = Field(default=True)


class UpdateStatusRequest(BaseModel):
    status: int = Field(..., ge=1, le=6)
    comment: str = Field(default="", max_length=5000)


class AddFollowupRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=10000)
