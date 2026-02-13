"""
High-level Active Directory service with secure password handling.

Passwords are NOT stored in OperationResult to prevent exposure in logs.
"""

from __future__ import annotations

import logging
from typing import Optional

from bot.models.schemas import ADUser, ADGroup, GPOInfo, GPOListResult, GroupListResult, OperationResult, SearchResult
from bot.services.ad_bot_mgmt import ADBotManagementService
from bot.services.ad_gpo import ADGPOService
from bot.services.ad_computers import ADComputerService
from bot.services.ad_groups import ADGroupService
from bot.services.ad_helpers import _generate_password, _invalidate_ad_cache
from bot.services.ad_servers import ADServerService
from bot.services.ad_users import ADUserService
from bot.services.ad_vmware import ADVmwareService
from bot.services.powershell_runner import PowerShellRunner
from bot.utils.cache import cached

logger = logging.getLogger(__name__)


class ADService:
    """Facade over all AD operations available to the bot."""

    def __init__(self, runner: PowerShellRunner | None = None) -> None:
        self._runner = runner or PowerShellRunner()
        self._users = ADUserService(self._runner)
        self._groups = ADGroupService(self._runner)
        self._servers = ADServerService(self._runner)
        self._computers = ADComputerService(self._runner)
        self._gpo = ADGPOService(self._runner)
        self._bot_mgmt = ADBotManagementService(self._runner)
        self._vmware = ADVmwareService()

    @cached()
    async def get_user(self, username: str, server: str | None = None) -> tuple[Optional[ADUser], Optional[str]]:
        return await self._users.get_user(username, server)

    @cached()
    async def get_computer(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._computers.get_computer(computer_name, server)

    async def create_user(
        self,
        username: str,
        first_name: str,
        last_name: str,
        ou_path: str,
        password: str | None = None,
        email: str = "",
        server: str | None = None,
    ) -> tuple[OperationResult, str]:
        return await self._users.create_user(
            username=username,
            first_name=first_name,
            last_name=last_name,
            ou_path=ou_path,
            password=password,
            email=email,
            server=server,
        )

    async def reset_password(
        self,
        username: str,
        new_password: str | None = None,
        server: str | None = None,
    ) -> tuple[OperationResult, str]:
        return await self._users.reset_password(username, new_password, server)

    async def disable_user(self, username: str, server: str | None = None) -> OperationResult:
        return await self._users.disable_user(username, server)

    async def enable_user(self, username: str, server: str | None = None) -> OperationResult:
        return await self._users.enable_user(username, server)

    async def unlock_user(self, username: str, server: str | None = None) -> OperationResult:
        return await self._users.unlock_user(username, server)

    async def add_to_group(self, username: str, group_name: str, server: str | None = None) -> OperationResult:
        return await self._groups.add_to_group(username, group_name, server)

    async def remove_from_group(self, username: str, group_name: str, server: str | None = None) -> OperationResult:
        return await self._groups.remove_from_group(username, group_name, server)

    @cached()
    async def get_group_members(
        self, group_name: str, server: str | None = None,
    ) -> tuple[Optional[ADGroup], Optional[str]]:
        return await self._groups.get_group_members(group_name, server)

    @cached()
    async def search_groups(
        self, query: str = "", server: str | None = None,
    ) -> tuple[Optional[GroupListResult], Optional[str]]:
        return await self._groups.search_groups(query, server)

    @cached()
    async def search_users(
        self, query: str, server: str | None = None,
    ) -> tuple[Optional[SearchResult], Optional[str]]:
        return await self._users.search_users(query, server)

    # ── All users ────────────────────────────────────────────────

    @cached()
    async def get_all_users(self, limit: int = 100, server: str | None = None) -> tuple[Optional[SearchResult], Optional[str]]:
        return await self._users.get_all_users(limit, server)

    # ── Domain Admins ────────────────────────────────────────────

    @cached()
    async def get_domain_admins(self, group_name: str = "Администраторы домена", server: str | None = None) -> tuple[Optional[SearchResult], Optional[str]]:
        return await self._users.get_domain_admins(group_name, server)

    # ── GPO operations ───────────────────────────────────────────

    @cached()
    async def get_gpo_list(self, server: str | None = None) -> tuple[Optional[GPOListResult], Optional[str]]:
        return await self._gpo.get_gpo_list(server)

    @cached()
    async def get_user_sessions(self, username: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._users.get_user_sessions(username, server)

    # ── Server management ─────────────────────────────────────────

    @cached()
    async def get_servers(self, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._servers.get_servers(server)

    async def disconnect_user(self, computer_name: str, username: str, server: str | None = None) -> OperationResult:
        return await self._servers.disconnect_user(computer_name, username, server)

    @cached()
    async def get_server_users(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._servers.get_server_users(computer_name, server)

    async def restart_server(self, computer_name: str, server: str | None = None) -> OperationResult:
        return await self._servers.restart_server(computer_name, server)

    async def restart_spooler(self, computer_name: str, server: str | None = None) -> OperationResult:
        return await self._servers.restart_spooler(computer_name, server)

    async def get_spooler_status(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._servers.get_spooler_status(computer_name, server)

    # ── Printers ────────────────────────────────────────────────

    async def get_printers(self, computer_name: str) -> tuple[Optional[dict], Optional[str]]:
        return await self._servers.get_printers(computer_name)

    async def get_printer_jobs(self, computer_name: str, printer_name: str) -> tuple[Optional[dict], Optional[str]]:
        return await self._servers.get_printer_jobs(computer_name, printer_name)

    async def clear_printer_jobs(self, computer_name: str, printer_name: str) -> OperationResult:
        return await self._servers.clear_printer_jobs(computer_name, printer_name)

    async def remove_print_job(self, computer_name: str, job_id: int) -> OperationResult:
        return await self._servers.remove_print_job(computer_name, job_id)

    async def pause_printer(self, computer_name: str, printer_name: str) -> OperationResult:
        return await self._servers.pause_printer(computer_name, printer_name)

    async def resume_printer(self, computer_name: str, printer_name: str) -> OperationResult:
        return await self._servers.resume_printer(computer_name, printer_name)

    async def run_remote_command(
        self, computer_name: str, command: str, server: str | None = None
    ) -> OperationResult:
        return await self._servers.run_remote_command(computer_name, command, server)

    @cached()
    async def get_events(self, computer_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._servers.get_events(computer_name, server)

    # ── VMware vCenter ───────────────────────────────────────────

    @cached()
    async def get_datacenters(self) -> tuple[Optional[list[dict]], Optional[str]]:
        return await self._vmware.get_datacenters()

    @cached()
    async def get_dc_hosts(self, dc_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        return await self._vmware.get_dc_hosts(dc_name)

    @cached()
    async def get_host_vms(self, host_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        return await self._vmware.get_host_vms(host_name)

    @cached()
    async def get_vms(self, query: str = "") -> tuple[Optional[dict], Optional[str]]:
        return await self._vmware.get_vms(query)

    async def vm_power(self, vm_name: str, action: str) -> OperationResult:
        result = await self._vmware.vm_power(vm_name, action)
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def set_user_description(
        self, username: str, description: str, server: str | None = None,
    ) -> OperationResult:
        return await self._users.set_user_description(username, description, server)

    async def set_group_description(
        self, group_name: str, description: str, server: str | None = None,
    ) -> OperationResult:
        return await self._groups.set_group_description(group_name, description, server)

    # ── Bot management (Tegridy Farms) ─────────────────────────────

    async def manage_bot(
        self,
        action: str,
        bot_name: str,
        bot_dir: str,
        bot_script: str = "bot.py",
    ) -> OperationResult:
        """Manage a bot process (status/start/stop/restart)."""
        return await self._bot_mgmt.manage_bot(action, bot_name, bot_dir, bot_script)

    async def run_bot_command(self, bot_dir: str, bot_command: str) -> OperationResult:
        """Execute a management command in a bot's directory."""
        return await self._bot_mgmt.run_bot_command(bot_dir, bot_command)

    @cached()
    async def get_gpo_info(self, gpo_name: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        return await self._gpo.get_gpo_info(gpo_name, server)
