"""
Computer-focused Active Directory operations.
"""

from __future__ import annotations

import logging
from typing import Optional

from bot.services.ad_helpers import _with_server
from bot.services.powershell_runner import PowerShellRunner

logger = logging.getLogger(__name__)


class ADComputerService:
    """Computer lookup operations for Active Directory."""

    def __init__(self, runner: PowerShellRunner) -> None:
        self._runner = runner

    async def get_computer(
        self, computer_name: str, server: str | None = None,
    ) -> tuple[Optional[dict], Optional[str]]:
        params = _with_server({"ComputerName": computer_name}, server)
        result = await self._runner.run_script("get_computer.ps1", params)
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        if not isinstance(result.data, dict):
            return None, "Invalid response"
        return result.data, None
