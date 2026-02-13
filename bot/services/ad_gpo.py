"""
Group Policy Object (GPO) operations.

This service isolates GPO-related commands from the main ADService
for easier maintenance and testing.
"""

from __future__ import annotations

from typing import Optional

from bot.models.schemas import GPOListResult
from bot.services.ad_helpers import _with_server
from bot.services.powershell_runner import PowerShellRunner


class ADGPOService:
    """GPO operations for Active Directory."""

    def __init__(self, runner: PowerShellRunner) -> None:
        self._runner = runner

    async def get_gpo_list(self, server: str | None = None) -> tuple[Optional[GPOListResult], Optional[str]]:
        result = await self._runner.run_script(
            "get_gpo_list.ps1",
            {"Server": server} if server else None,
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            gpo_list = GPOListResult.model_validate(result.data)
            return gpo_list, None
        except Exception as exc:
            return None, str(exc)

    async def get_gpo_info(self, gpo_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_gpo_report.ps1",
            _with_server({"GPOName": gpo_name}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None
