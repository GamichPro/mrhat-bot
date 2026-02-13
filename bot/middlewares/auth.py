"""
Authentication middleware.

Checks that the Telegram user sending a message or callback is authorized.
Unauthorized users receive a rejection message and the handler is NOT called.

Refactored as part of Mr. Hat Chronicles — eliminated code duplication
by using BaseEventMiddleware.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Awaitable, Callable

from aiogram.types import CallbackQuery, Message, TelegramObject

from config.settings import UserRole, settings
from bot.middlewares.base import BaseEventMiddleware

logger = logging.getLogger(__name__)


class StrictPrivateAndDashboardMiddleware(BaseEventMiddleware):
    """Hard scope guard.

    Mr. Hat only interacts:
    - In private chats with known personas (and OWNER).
    - In the pinned GLPI dashboard topic (callbacks only).

    Everything else is silently ignored.
    """

    @staticmethod
    def _dashboard_chat_id() -> int:
        return settings.bot.dashboard_chat_id

    @staticmethod
    def _dashboard_thread_id() -> int:
        return settings.bot.dashboard_thread_id

    @staticmethod
    def _allowed_user_ids() -> set[int]:
        # Lazy import: keep middleware light and avoid import-time side effects.
        try:
            from bot.services.glpi_assignments import CHARACTER_USER_IDS
            ids = set(int(x) for x in CHARACTER_USER_IDS.values())
        except Exception:
            ids = set()

        # Owner is always allowed, but still only in private chats and dashboard.
        if getattr(settings.bot, "owner_id", None):
            try:
                ids.add(int(settings.bot.owner_id))
            except Exception:
                pass
        return ids

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user_id = self.extract_user_id(event)
        chat_id = self.extract_chat_id(event)
        thread_id = self.extract_thread_id(event)

        # Always ignore explicitly blocked chats.
        if chat_id is not None and chat_id in settings.bot.blocked_chat_ids:
            return None

        if user_id is None:
            return None

        if user_id not in self._allowed_user_ids():
            return None

        # Messages: allow only private chats OR the allowed group topic.
        if isinstance(event, Message):
            if getattr(event.chat, "type", None) == "private":
                return await handler(event, data)

            if chat_id == self._dashboard_chat_id() and thread_id == self._dashboard_thread_id():
                return await handler(event, data)

            return None

        # Callback queries: allow private, plus the allowed group topic.
        if isinstance(event, CallbackQuery):
            payload = event.data or ""

            if event.message and getattr(event.message.chat, "type", None) == "private":
                return await handler(event, data)

            if (
                chat_id == self._dashboard_chat_id()
                and thread_id == self._dashboard_thread_id()
                and (payload.startswith("glpi:") or payload in {"noop", "menu:close"})
            ):
                return await handler(event, data)

            return None

        return None


class PublicGlpiOnlyMiddleware(BaseEventMiddleware):
    """Global gate: everyone gets GLPI; everything else is OWNER-only.

    For non-owner users:
    - In private chats: any non-command message opens the GLPI menu.
    - Any command except GLPI-related ones is replaced with the GLPI menu.
    - Callback queries are allowed only for GLPI menus (and menu close).

    This keeps non-GLPI features effectively hidden and unreachable.
    """

    _ALLOWED_COMMANDS: frozenset[str] = frozenset({
        "glpi",
        "new",
    })

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user_id = self.extract_user_id(event)
        chat_id = self.extract_chat_id(event)

        # Always ignore explicitly blocked chats.
        if chat_id is not None and chat_id in settings.bot.blocked_chat_ids:
            return None

        # If we cannot identify the user, don't try to gate.
        if user_id is None:
            return await handler(event, data)

        # Owner has full access (admin features are opened via /admin).
        if settings.is_owner(user_id):
            return await handler(event, data)

        # Non-owner: GLPI-only.
        if isinstance(event, Message):
            cmd = _command_from_message(event)

            # In the allowed group topic we let GLPI handlers decide what to do
            # (they can refresh/pin the menu and clean up messages).
            if (
                chat_id == settings.bot.dashboard_chat_id
                and self.extract_thread_id(event) == settings.bot.dashboard_thread_id
            ):
                return await handler(event, data)

            if cmd:
                if cmd in self._ALLOWED_COMMANDS:
                    return await handler(event, data)

                await self._show_glpi_menu(event)
                return None

            # Only auto-open GLPI in private chats to avoid group spam.
            # Important: do NOT interfere with active FSM flows (ticket creation etc.).
            if getattr(event.chat, "type", None) == "private":
                state = data.get("state")
                if state is not None:
                    try:
                        if await state.get_state():
                            return await handler(event, data)
                    except Exception:
                        # If FSM is misconfigured, fall back to showing the menu.
                        pass

                await self._show_glpi_menu(event)
            return None

        if isinstance(event, CallbackQuery):
            payload = event.data or ""

            # Block KB/Projects for non-owner.
            if payload.startswith("glpi:kb") or payload.startswith("glpi:projects"):
                await event.answer("Доступно только OWNER через /admin.", show_alert=True)
                return None

            if payload.startswith("glpi:") or payload in {"menu:close", "noop"}:
                return await handler(event, data)

            await event.answer("Доступно только GLPI.", show_alert=True)
            return None

        return await handler(event, data)

    @staticmethod
    async def _show_glpi_menu(message: Message) -> None:
        # Lazy import to avoid import-time side effects.
        from bot.handlers.glpi_kb import GLPI_MENU_TEXT, build_glpi_menu_kb

        await message.answer(
            GLPI_MENU_TEXT,
            parse_mode="HTML",
            reply_markup=build_glpi_menu_kb(),
        )


_COMMAND_ROLE: dict[str, UserRole] = {
    # Operator (read-only)
    "start": UserRole.OPERATOR,
    "menu": UserRole.OPERATOR,
    "help": UserRole.OPERATOR,
    "domain": UserRole.OPERATOR,
    "ad": UserRole.OPERATOR,
    "servers": UserRole.OPERATOR,
    "printers": UserRole.OPERATOR,
    "net": UserRole.OPERATOR,
    "netlast": UserRole.OPERATOR,
    "vms": UserRole.OPERATOR,
    "glpi": UserRole.OPERATOR,
    "new": UserRole.OPERATOR,
    "kb": UserRole.OPERATOR,
    "talk": UserRole.OPERATOR,
    "health": UserRole.OPERATOR,
    "cache_stats": UserRole.OPERATOR,
    "userinfo": UserRole.OPERATOR,
    "ui": UserRole.OPERATOR,
    "user": UserRole.OPERATOR,
    "search": UserRole.OPERATOR,
    "s": UserRole.OPERATOR,
    "find": UserRole.OPERATOR,
    "allusers": UserRole.OPERATOR,
    "groups": UserRole.OPERATOR,
    "g": UserRole.OPERATOR,
    "groupmembers": UserRole.OPERATOR,
    "domainadmins": UserRole.OPERATOR,
    "sessions": UserRole.OPERATOR,
    "gpolist": UserRole.OPERATOR,
    "gpoinfo": UserRole.OPERATOR,

    # Admin
    "resetpw": UserRole.ADMIN,
    "rp": UserRole.ADMIN,
    "reset": UserRole.ADMIN,
    "disableuser": UserRole.ADMIN,
    "dis": UserRole.ADMIN,
    "enableuser": UserRole.ADMIN,
    "en": UserRole.ADMIN,
    "unlockuser": UserRole.ADMIN,
    "setdescription": UserRole.ADMIN,
    "addtogroup": UserRole.ADMIN,
    "removefromgroup": UserRole.ADMIN,

    # Superadmin
    "adduser": UserRole.SUPERADMIN,
    "restart": UserRole.SUPERADMIN,
    "debug": UserRole.SUPERADMIN,
    "purge": UserRole.SUPERADMIN,
}

# Callback role requirements by prefix
_SUPERADMIN_PREFIXES = (
    "srvcon", "conrun", "concancel", "conexit",
    "tgbot_do", "tgcmd", "menu:restart", "menu:purge", "menu:purge_ok", "menu:debug",
    "srvrb", "srvrb_ok", "srvdc", "srvdc_ok",
)
_ADMIN_PREFIXES = (
    "resetpw", "disreq", "disable", "enable", "unlock", "setdesc", "addgrp", "rmgrp",
    "setpw",
)


class OwnerOnlyMiddleware(BaseEventMiddleware):
    """
    Global outer middleware that silently ignores all updates
    from users not in the allowed list.
    
    This is the first line of defense — if you're not on the list,
    Mr. Hat doesn't even acknowledge your existence.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user_id = self.extract_user_id(event)
        chat_id = self.extract_chat_id(event)
        thread_id = self.extract_thread_id(event)

        # Hard block for explicitly banned chats (no commands executed there)
        if chat_id is not None and chat_id in settings.bot.blocked_chat_ids:
            return None  # silently ignore
        
        if user_id is not None and not settings.is_allowed_user(user_id):
            # Allow through if from an allowed chat or topic
            if not self._is_from_allowed_source(chat_id, thread_id):
                return None  # silently ignore
        
        return await handler(event, data)

    @staticmethod
    def _is_from_allowed_source(chat_id: int | None, thread_id: int | None) -> bool:
        """Check if message comes from an allowed chat or topic."""
        if chat_id is not None and chat_id in settings.bot.allowed_chat_ids:
            return True
        if chat_id is not None and thread_id is not None:
            if (chat_id, thread_id) in settings.bot.allowed_topics_set:
                return True
        return False


def _command_from_message(message: Message) -> str | None:
    text = (message.text or "").strip()
    if not text.startswith("/"):
        return None
    cmd = text.split()[0][1:]
    # strip bot username (/cmd@bot)
    cmd = cmd.split("@", 1)[0]
    return cmd.lower()


def _required_role(event: TelegramObject) -> UserRole | None:
    if isinstance(event, Message):
        cmd = _command_from_message(event)
        if not cmd:
            return None
        return _COMMAND_ROLE.get(cmd, UserRole.ADMIN)

    if isinstance(event, CallbackQuery):
        data = event.data or ""
        for prefix in _SUPERADMIN_PREFIXES:
            if data.startswith(prefix):
                return UserRole.SUPERADMIN
        for prefix in _ADMIN_PREFIXES:
            if data.startswith(prefix):
                return UserRole.ADMIN
        return UserRole.OPERATOR

    return None


def _has_required_role(user_id: int, required: UserRole) -> bool:
    if required == UserRole.SUPERADMIN:
        return settings.is_superadmin(user_id)
    if required == UserRole.ADMIN:
        return settings.is_admin(user_id)
    if required == UserRole.OPERATOR:
        return settings.is_operator(user_id)
    return False


class AuthMiddleware(BaseEventMiddleware):
    """
    Outer middleware that blocks non-admin users with a rejection message.

    Attach it to every router that requires admin access::

        router.message.middleware(AuthMiddleware())
        router.callback_query.middleware(AuthMiddleware())
    
    Unlike OwnerOnlyMiddleware, this one tells users they're not welcome.
    Mr. Hat believes in clear communication.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user_id = self.extract_user_id(event)

        if user_id is None:
            logger.warning("Could not extract user_id from event %s", type(event).__name__)
            return None

        chat_id = self.extract_chat_id(event)
        thread_id = self.extract_thread_id(event)

        if (
            not settings.is_superadmin(user_id)
            and not settings.is_allowed_user(user_id)
            and not self._is_allowed_chat(chat_id)
            and not self._is_allowed_topic(chat_id, thread_id)
        ):
            logger.warning(
                "Unauthorized access attempt: user_id=%d chat_id=%s thread_id=%s allowed_user=%s superadmin=%s",
                user_id,
                chat_id,
                thread_id,
                settings.is_allowed_user(user_id),
                settings.is_superadmin(user_id),
            )
            await self._reject(event)
            return None

        required = _required_role(event)
        if required is not None and not _has_required_role(user_id, required):
            await self._reject(event, reason="Недостаточно прав")
            return None

        return await handler(event, data)

    @staticmethod
    def _is_allowed_chat(chat_id: int | None) -> bool:
        """Check if chat is in the global allowed list."""
        if chat_id is None:
            return False
        return chat_id in settings.bot.allowed_chat_ids

    @staticmethod
    def _is_allowed_topic(chat_id: int | None, thread_id: int | None) -> bool:
        """Check if specific topic (forum thread) is allowed."""
        if chat_id is None or thread_id is None:
            return False
        return (chat_id, thread_id) in settings.bot.allowed_topics_set

    async def _reject(self, event: TelegramObject, reason: str | None = None) -> None:
        """Send rejection message to unauthorized user."""
        text = reason or "Доступ запрещён. У вас нет прав для использования этого бота."

        message = self.extract_message(event)
        if message:
            await message.answer(text)
        elif isinstance(event, CallbackQuery):
            await event.answer(text, show_alert=True)
