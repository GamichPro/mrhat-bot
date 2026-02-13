"""
Group-focused Active Directory operations.

This service isolates group-related commands from the main ADService
for easier maintenance and testing.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from bot.models.schemas import ADGroup, GroupListResult, OperationResult
from bot.services.ad_helpers import _invalidate_ad_cache, _with_server
from bot.services.powershell_runner import PowerShellRunner

logger = logging.getLogger(__name__)


class ADGroupService:
    """Group management operations for Active Directory."""

    def __init__(self, runner: PowerShellRunner) -> None:
        self._runner = runner

    async def add_to_group(self, username: str, group_name: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "add_to_group.ps1",
            _with_server({"Username": username, "GroupName": group_name}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def remove_from_group(self, username: str, group_name: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "remove_from_group.ps1",
            _with_server({"Username": username, "GroupName": group_name}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def get_group_members(
        self, group_name: str, server: str | None = None,
    ) -> tuple[Optional[ADGroup], Optional[str]]:
        result = await self._runner.run_script(
            "get_group_members.ps1",
            _with_server({"GroupName": group_name}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            group = ADGroup.model_validate(result.data)
            return group, None
        except Exception as exc:
            logger.error("Failed to parse ADGroup: %s", exc)
            return None, str(exc)

    async def search_groups(
        self, query: str = "", server: str | None = None,
    ) -> tuple[Optional[GroupListResult], Optional[str]]:
        params: dict[str, Any] = {}
        if query:
            params["Filter"] = query
        result = await self._runner.run_script(
            "search_groups.ps1",
            _with_server(params, server) if params else ({"Server": server} if server else None),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            group_list = GroupListResult.model_validate(result.data)
            return group_list, None
        except Exception as exc:
            logger.error("Failed to parse GroupListResult: %s", exc)
            return None, str(exc)

    async def set_group_description(
        self, group_name: str, description: str, server: str | None = None,
    ) -> OperationResult:
        result = await self._runner.run_script(
            "set_description.ps1",
            _with_server({
                "Identity": group_name,
                "Description": description,
                "ObjectType": "group",
            }, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result
