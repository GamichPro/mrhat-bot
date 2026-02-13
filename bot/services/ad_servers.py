"""
Server-focused Active Directory operations.

This service isolates server-related commands from the main ADService
for easier maintenance and testing.
"""

from __future__ import annotations

from typing import Optional

from bot.models.schemas import OperationResult
from bot.services.ad_helpers import _invalidate_ad_cache, _with_server
from bot.services.powershell_runner import PowerShellRunner


class ADServerService:
    """Server management operations for Active Directory."""

    def __init__(self, runner: PowerShellRunner) -> None:
        self._runner = runner

    async def get_servers(self, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_servers.ps1",
            {"Server": server} if server else None,
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None

    async def disconnect_user(self, computer_name: str, username: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "disconnect_user.ps1",
            _with_server({"ComputerName": computer_name, "Username": username}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def get_server_users(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_server_users.ps1",
            _with_server({"ComputerName": computer_name}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None

    async def restart_server(self, computer_name: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "restart_server.ps1",
            _with_server({"ComputerName": computer_name}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def restart_spooler(self, computer_name: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "restart_spooler.ps1",
            _with_server({"ComputerName": computer_name}, server),
            timeout=60,
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def get_spooler_status(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_spooler_status.ps1",
            _with_server({"ComputerName": computer_name}, server),
            timeout=60,
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None

    async def run_remote_command(
        self, computer_name: str, command: str, server: str | None = None
    ) -> OperationResult:
        result = await self._runner.run_script(
            "remote_command.ps1",
            _with_server({"ComputerName": computer_name, "Command": command}, server),
            timeout=60,
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    # ── Printer management ───────────────────────────────────────

    async def get_printers(self, computer_name: str) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_printers.ps1",
            {"ComputerName": computer_name},
            timeout=60,
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None

    async def get_printer_jobs(self, computer_name: str, printer_name: str) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_printer_jobs.ps1",
            {"ComputerName": computer_name, "PrinterName": printer_name},
            timeout=60,
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None

    async def clear_printer_jobs(self, computer_name: str, printer_name: str) -> OperationResult:
        result = await self._runner.run_script(
            "clear_printer_jobs.ps1",
            {"ComputerName": computer_name, "PrinterName": printer_name},
            timeout=60,
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def remove_print_job(self, computer_name: str, job_id: int) -> OperationResult:
        result = await self._runner.run_script(
            "remove_print_job.ps1",
            {"ComputerName": computer_name, "JobId": job_id},
            timeout=60,
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def pause_printer(self, computer_name: str, printer_name: str) -> OperationResult:
        result = await self._runner.run_script(
            "pause_printer.ps1",
            {"ComputerName": computer_name, "PrinterName": printer_name},
            timeout=60,
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def resume_printer(self, computer_name: str, printer_name: str) -> OperationResult:
        result = await self._runner.run_script(
            "resume_printer.ps1",
            {"ComputerName": computer_name, "PrinterName": printer_name},
            timeout=60,
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def get_events(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        result = await self._runner.run_script(
            "get_events.ps1",
            _with_server({"ComputerName": computer_name}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        return result.data, None
