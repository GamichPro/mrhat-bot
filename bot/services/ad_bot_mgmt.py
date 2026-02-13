"""
Bot management operations (Tegridy Farms helpers).

Isolated to keep ADService lean and focused.
"""

from __future__ import annotations

from bot.models.schemas import OperationResult
from bot.services.powershell_runner import PowerShellRunner
from config.settings import settings


class ADBotManagementService:
    """Start/stop/restart bot processes and run bot commands."""

    def __init__(self, runner: PowerShellRunner) -> None:
        self._runner = runner

    @staticmethod
    def _is_command_allowed(cmd: str) -> bool:
        allowlist = settings.bot.allowed_bot_commands
        if not allowlist:
            return False
        cmd_l = cmd.strip().lower()
        for item in allowlist:
            item_l = item.lower()
            if item_l.endswith("*"):
                if cmd_l.startswith(item_l[:-1]):
                    return True
            elif cmd_l == item_l:
                return True
        return False

    async def manage_bot(
        self,
        action: str,
        bot_name: str,
        bot_dir: str,
        bot_script: str = "bot.py",
    ) -> OperationResult:
        return await self._runner.run_script(
            "manage_bot.ps1",
            {
                "Action": action,
                "BotName": bot_name,
                "BotDir": bot_dir,
                "BotScript": bot_script,
            },
            timeout=30,
        )

    async def run_bot_command(self, bot_dir: str, bot_command: str) -> OperationResult:
        if not self._is_command_allowed(bot_command):
            return OperationResult(
                success=False,
                error="Command is not allowed by policy",
            )
        return await self._runner.run_script(
            "run_bot_command.ps1",
            {"BotDir": bot_dir, "BotCommand": bot_command},
            timeout=30,
        )
