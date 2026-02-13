"""
Asynchronous PowerShell script executor with security validation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from config.settings import settings, SCRIPTS_DIR
from bot.models.schemas import OperationResult

logger = logging.getLogger(__name__)


class PowerShellRunner:
    """Low-level async wrapper around PowerShell invocations with input validation."""

    SAFE_PATTERNS = {
        'Username': r'^[a-zA-Z0-9._\-]{1,64}$',
        'FirstName': r'^[a-zA-Zа-яА-ЯёЁ\s\-\']{1,64}$',
        'LastName': r'^[a-zA-Zа-яА-ЯёЁ\s\-\']{1,64}$',
        'Email': r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$',
        'GroupName': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{1,256}$',
        'OUPath': r'^(OU|CN)=.*(DC=)+',
        'NewPassword': r'^.{12,256}$',
        'MustChangePassword': r'^(True|False|true|false)$',
        'Filter': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-@\s]{1,100}$',
        'GPOName': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{1,256}$',
        'Limit': r'^\d{1,4}$',
        'Server': r'^[a-zA-Z0-9.\-]{1,256}$',
        'ComputerName': r'^[a-zA-Z0-9.\-]{1,256}$',
        'LogName': r'^[a-zA-Z]{1,50}$',
        'MaxEvents': r'^\d{1,3}$',
        'VCenterServer': r'^[a-zA-Z0-9.\-]{1,256}$',
        'VCenterUser': r'^[a-zA-Z0-9._@\-\\]{1,256}$',
        'VCenterPassword': r'^.{1,256}$',
        'VMName': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{1,256}$',
        'Action': r'^(start|stop|restart|shutdown|list|create|remove|revert|status)$',
        'BotName': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{1,64}$',
        'BotDir': r'^[a-zA-Z]:\\[\w.\-\\]+$',
        'BotScript': r'^[a-zA-Z0-9._\-]{1,64}$',
        'BotCommand': r'^[a-zA-Z0-9._\-\s]{1,256}$',
        'SnapshotName': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{0,256}$',
        'Description': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s,;:!?()\'\"]{0,1024}$',
        'ObjectType': r'^(user|group)$',
        'Identity': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{1,256}$',
        'Command': r'^.{1,500}$',  # Remote commands - validated separately
        'PrinterName': r'^[a-zA-Zа-яА-ЯёЁ0-9._\-\s]{1,256}$',
        'JobId': r'^\d{1,10}$',
    }

    def __init__(
        self,
        powershell_path: str | None = None,
        scripts_dir: Path | None = None,
        timeout: int | None = None,
    ) -> None:
        self._ps_path = powershell_path or settings.ad.powershell_path
        self._scripts_dir = scripts_dir or SCRIPTS_DIR
        self._timeout = timeout or settings.ad.operation_timeout

    async def run_script(
        self,
        script_name: str,
        params: dict[str, Any] | None = None,
        timeout: int | None = None,
    ) -> OperationResult:
        script_path = self._scripts_dir / script_name
        if not script_path.exists():
            return OperationResult(
                success=False,
                error=f"Script not found: {script_name}",
            )

        if params:
            try:
                self._validate_params(params)
            except ValueError as e:
                logger.error("Parameter validation failed for %s: %s", script_name, e)
                return OperationResult(
                    success=False,
                    error="Invalid parameters provided",
                )

        cmd = self._build_command(script_path, params)

        safe_params = self._mask_sensitive_params(params or {})
        logger.info("PS exec: %s %s", script_name, safe_params)

        effective_timeout = timeout or self._timeout
        try:
            result = await self._execute(cmd, timeout=effective_timeout)
        except asyncio.TimeoutError:
            logger.error("Timeout (%ss) for %s", effective_timeout, script_name)
            return OperationResult(
                success=False,
                error=f"Script timed out after {effective_timeout}s",
            )
        except Exception:
            logger.exception("Unexpected error running %s", script_name)
            return OperationResult(success=False, error="Operation failed")

        return self._parse_output(result)

    def _validate_params(self, params: dict[str, Any]) -> None:
        for key, value in params.items():
            self._validate_param(key, value)

    def _validate_param(self, key: str, value: Any) -> None:
        str_value = str(value)

        if not isinstance(value, (str, int, bool)):
            raise ValueError(f"Invalid type for {key}: {type(value).__name__}")

        if len(str_value) > 1000:
            raise ValueError(f"Parameter {key} exceeds max length")

        if key in self.SAFE_PATTERNS:
            pattern = self.SAFE_PATTERNS[key]
            if not re.match(pattern, str_value):
                raise ValueError(f"Invalid format for {key}")

        dangerous_chars = [';', '|', '&', '`', '$', '(', ')', '{', '}', '[', ']']
        if key not in ('OUPath', 'Password', 'NewPassword', 'VCenterPassword', 'Command', 'BotDir'):
            for char in dangerous_chars:
                if char in str_value:
                    raise ValueError(f"Parameter {key} contains forbidden character: '{char}'")

    def _build_command(
        self,
        script_path: Path,
        params: dict[str, Any] | None,
    ) -> list[str]:
        # Build the inner script call with parameters
        ps_args = ""
        if params:
            for key, value in params.items():
                escaped_value = str(value).replace("'", "''")
                ps_args += f" -{key} '{escaped_value}'"

        # Wrap in a command that sets UTF-8 output encoding first
        inner_command = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            f"& '{script_path}'{ps_args}"
        )

        cmd: list[str] = [
            self._ps_path,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy", "Bypass",
            "-Command", inner_command,
        ]
        return cmd

    async def _execute(self, cmd: list[str], timeout: int | None = None) -> tuple[str, str, int]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        effective_timeout = timeout or self._timeout
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(),
            timeout=effective_timeout,
        )
        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
        returncode = process.returncode or 0

        if stderr:
            logger.debug("PS stderr: %s", stderr[:300])

        logger.debug(
            "PS result (rc=%d): stdout=%s",
            returncode, stdout[:500],
        )
        return stdout, stderr, returncode

    @staticmethod
    def _parse_output(result: tuple[str, str, int]) -> OperationResult:
        stdout, stderr, returncode = result

        if not stdout:
            return OperationResult(
                success=False,
                error="Operation failed. Please contact administrator.",
            )

        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as exc:
            logger.error("JSON parse error: %s | raw: %s", exc, stdout[:300])
            return OperationResult(
                success=False,
                error="Invalid response from operation",
            )

        return OperationResult(
            success=data.get("success", False),
            data=data.get("data"),
            error=data.get("error"),
        )

    @staticmethod
    def _mask_sensitive_params(params: dict[str, Any]) -> dict[str, str]:
        sensitive_keys = {'Password', 'NewPassword', 'ServicePassword', 'VCenterPassword'}
        return {
            k: '***MASKED***' if k in sensitive_keys else str(v)
            for k, v in params.items()
        }
