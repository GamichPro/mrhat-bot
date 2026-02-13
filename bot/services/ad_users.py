"""
User-focused Active Directory operations.

This service isolates user-related commands from the main ADService
for easier maintenance and testing.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from config.settings import settings
from bot.models.schemas import ADUser, OperationResult, SearchResult
from bot.services.ad_helpers import _generate_password, _invalidate_ad_cache, _with_server
from bot.services.powershell_runner import PowerShellRunner

logger = logging.getLogger(__name__)


def _sanitize_filter(query: str) -> str:
    cleaned = re.sub(r"[^a-zA-Zа-яА-ЯёЁ0-9._\-@\s]", " ", query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:100]


class ADUserService:
    """User management operations for Active Directory."""

    def __init__(self, runner: PowerShellRunner) -> None:
        self._runner = runner

    async def get_user(self, username: str, server: str | None = None) -> tuple[Optional[ADUser], Optional[str]]:
        result = await self._runner.run_script(
            "get_user.ps1",
            _with_server({"Username": username}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            user = ADUser.model_validate(result.data)
            return user, None
        except Exception as exc:
            logger.error("Failed to parse ADUser: %s", exc)
            return None, str(exc)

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
        """Create a new AD user account. Returns (OperationResult, generated_password)."""
        password_to_use = password or _generate_password()

        params: dict[str, str] = {
            "Username": username,
            "FirstName": first_name,
            "LastName": last_name,
            "Password": password_to_use,
            "OUPath": ou_path,
        }
        if email:
            params["Email"] = email

        result = await self._runner.run_script("add_user.ps1", _with_server(params, server))

        if result.success and result.data is not None:
            result.data.pop("GeneratedPassword", None)
            result.data.pop("Password", None)

        if result.success:
            await _invalidate_ad_cache()

        return result, password_to_use

    async def reset_password(
        self,
        username: str,
        new_password: str | None = None,
        server: str | None = None,
    ) -> tuple[OperationResult, str]:
        """Reset user password. Returns (OperationResult, new_password)."""
        new_password_to_use = new_password or _generate_password()

        result = await self._runner.run_script(
            "reset_password.ps1",
            _with_server({
                "Username": username,
                "NewPassword": new_password_to_use,
                "MustChangePassword": str(settings.ad.force_change_password),
            }, server),
        )

        if result.success and result.data is not None:
            result.data.pop("NewPassword", None)
            result.data.pop("Password", None)

        if result.success:
            await _invalidate_ad_cache()

        return result, new_password_to_use

    async def disable_user(self, username: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "disable_user.ps1",
            _with_server({"Username": username}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def enable_user(self, username: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "enable_user.ps1",
            _with_server({"Username": username}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def unlock_user(self, username: str, server: str | None = None) -> OperationResult:
        result = await self._runner.run_script(
            "unlock_account.ps1",
            _with_server({"Username": username}, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def set_user_description(
        self, username: str, description: str, server: str | None = None,
    ) -> OperationResult:
        result = await self._runner.run_script(
            "set_description.ps1",
            _with_server({
                "Identity": username,
                "Description": description,
                "ObjectType": "user",
            }, server),
        )
        if result.success:
            await _invalidate_ad_cache()
        return result

    async def search_users(
        self, query: str, server: str | None = None,
    ) -> tuple[Optional[SearchResult], Optional[str]]:
        safe_query = _sanitize_filter(query)
        if not safe_query:
            return None, "Некорректный запрос поиска"

        result = await self._runner.run_script(
            "search_users.ps1",
            _with_server({"Filter": safe_query}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            search = SearchResult.model_validate(result.data)
            return search, None
        except Exception as exc:
            logger.error("Failed to parse SearchResult: %s", exc)
            return None, str(exc)

    async def get_all_users(self, limit: int = 100, server: str | None = None) -> tuple[Optional[SearchResult], Optional[str]]:
        result = await self._runner.run_script(
            "get_all_users.ps1",
            _with_server({"Limit": limit}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            search = SearchResult.model_validate(result.data)
            return search, None
        except Exception as exc:
            logger.error("Failed to parse all users: %s", exc)
            return None, str(exc)

    async def get_domain_admins(self, group_name: str = "Администраторы домена", server: str | None = None) -> tuple[Optional[SearchResult], Optional[str]]:
        result = await self._runner.run_script(
            "get_domain_admins.ps1",
            _with_server({"GroupName": group_name}, server),
        )
        if not result.success or result.data is None:
            return None, result.error or "Unknown error"
        try:
            data = result.data
            sr = SearchResult(
                users=[ADUser.model_validate(m) for m in data.get("Members", [])],
                count=data.get("Count", 0),
            )
            return sr, None
        except Exception as exc:
            logger.error("Failed to parse domain admins: %s", exc)
            return None, str(exc)

    async def get_user_sessions(self, username: str, server: str | None = None) -> tuple[Optional[dict], Optional[str]]:
        base_timeout = settings.ad.sessions_timeout
        timeout = max(5, int(base_timeout))

        result = await self._runner.run_script(
            "get_user_sessions.ps1",
            _with_server({"Username": username}, server),
            timeout=timeout,
        )

        if (
            (not result.success or result.data is None)
            and result.error
            and "timed out" in result.error.lower()
        ):
            retry_timeout = max(timeout, int(base_timeout * 2))
            result = await self._runner.run_script(
                "get_user_sessions.ps1",
                _with_server({"Username": username}, server),
                timeout=retry_timeout,
            )

        if not result.success or result.data is None:
            return None, result.error or "Неизвестная ошибка"
        return result.data, None
