"""
Helper utilities for validation and formatting AD data for Telegram.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aiogram.fsm.context import FSMContext
    from aiogram.types import Message

from config.settings import DOMAINS

from bot.models.schemas import ADGroup, ADUser, GPOInfo, GPOListResult, SearchResult

# ── Domain helper ─────────────────────────────────────────────


async def require_domain(
    message: Message, state: FSMContext, allow_all: bool = True
) -> str | None:
    """Return selected domain or default to all domains if allowed."""
    data = await state.get_data()
    domain = data.get("domain")

    if not domain and allow_all:
        domain = "all"
        await state.update_data(domain=domain)
        return domain

    if not domain:
        await message.answer("Сначала выберите домен: /domain")
        return None

    if domain == "all" and not allow_all:
        await message.answer(
            "Для этой команды нужен конкретный домен. Выберите домен: /domain"
        )
        return None

    return domain


def resolve_domains(domain: str | None) -> list[str]:
    """Resolve domain selector to concrete domain list."""
    if not domain or domain == "all":
        return list(DOMAINS.keys())
    if domain in DOMAINS:
        return [domain]
    return []


# ── Validation helpers ─────────────────────────────────────────


def validate_username(username: str) -> bool:
    """Validate AD username format."""
    if not username or len(username) > 20:
        return False
    return bool(re.match(r"^[a-zA-Z0-9._\-]+$", username))


def validate_group_name(group_name: str) -> bool:
    """Validate AD group name format."""
    if not group_name or len(group_name) > 256:
        return False
    return bool(re.match(r"^[a-zA-Z0-9._\-\s]+$", group_name))


def validate_ou_path(ou_path: str) -> bool:
    """Validate DN format for OU path."""
    if not ou_path or len(ou_path) > 2000:
        return False
    return bool(re.match(r"^(OU|CN)=.*(DC=)+", ou_path))


def validate_email(email: str) -> bool:
    """Validate email format. Empty is OK (optional)."""
    if not email:
        return True
    if len(email) > 254:
        return False
    return bool(
        re.match(
            r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$",
            email,
        )
    )


# ── Formatting helpers ─────────────────────────────────────────


def format_user_info(user: ADUser) -> str:
    """Format an ADUser into a readable Telegram message (HTML parse mode)."""
    status_icon = "Активен" if user.enabled else "Отключён"
    lock_status = "ЗАБЛОКИРОВАН" if user.locked_out else "ОК"

    display_name = user.name or user.sam_account_name or "N/A"

    lines = [
        f"<b>Пользователь: {_esc(display_name)}</b>",
        "",
        f"Логин:         <code>{_esc(user.sam_account_name)}</code>",
        f"Статус:        {status_icon}",
        f"Блокировка:    {lock_status}",
        f"Email:         {_esc(user.email or 'N/A')}",
        f"Последний вход: {user.last_logon_date or 'N/A'}",
    ]

    if user.member_of:
        groups = ", ".join(user.member_of[:15])
        if len(user.member_of) > 15:
            groups += f" ... (+{len(user.member_of) - 15})"
        lines.append(f"Группы:        {_esc(groups)}")

    if user.distinguished_name:
        lines.append(f"DN:            <code>{_esc(user.distinguished_name)}</code>")

    return "\n".join(lines)


def format_group_members(group: ADGroup) -> str:
    """Format group membership list for Telegram (HTML)."""
    lines = [
        f"<b>Группа: {_esc(group.group_name)}</b>",
    ]
    if group.description:
        lines.append(f"Описание: {_esc(group.description)}")
    lines.append(f"Участников ({group.count}):")
    lines.append("")

    if not group.members:
        lines.append("  (пусто)")
    else:
        for i, member in enumerate(group.members[:50], start=1):
            status = "+" if member.enabled else "-"
            member_name = member.name or member.sam_account_name or "N/A"
            lines.append(
                f"  {i}. [{status}] <code>{_esc(member.sam_account_name)}</code>"
                f" - {_esc(member_name)}"
            )
        if group.count > 50:
            lines.append(f"  ... и ещё {group.count - 50}")

    return "\n".join(lines)


def format_search_results(result: SearchResult) -> str:
    """Format search results for Telegram (HTML)."""
    if result.count == 0:
        return "Пользователи не найдены."

    lines = [f"<b>Найдено {result.count} пользователь(ей):</b>", ""]

    for i, user in enumerate(result.users[:30], start=1):
        status = "+" if user.enabled else "-"
        display_name = user.name or user.sam_account_name or "N/A"
        lines.append(
            f"  {i}. [{status}] <code>{_esc(user.sam_account_name)}</code>"
            f" - {_esc(display_name)}"
        )
    if result.count > 30:
        lines.append(f"  ... и ещё {result.count - 30}")

    return "\n".join(lines)


def format_operation_success(action: str, details: str = "") -> str:
    """Generic success message."""
    msg = f"<b>Готово:</b> {action}"
    if details:
        msg += f"\n{details}"
    return msg


def format_operation_error(action: str, error: str) -> str:
    """Generic error message -- does not expose internal details."""
    return f"<b>Ошибка ({_esc(action)}):</b>\nОперация не выполнена. Обратитесь к администратору."


def format_gpo_list(result: GPOListResult) -> str:
    """Format GPO list for Telegram (HTML)."""
    if result.count == 0:
        return "GPO не найдены."

    lines = [f"<b>Групповые политики ({result.count}):</b>", ""]

    for i, gpo in enumerate(result.gpos[:50], start=1):
        status = gpo.gpo_status or "Unknown"
        lines.append(f"  {i}. <code>{_esc(gpo.display_name)}</code> [{status}]")
    if result.count > 50:
        lines.append(f"  ... и ещё {result.count - 50}")

    return "\n".join(lines)


def format_gpo_info(data: dict) -> str:
    """Format detailed GPO info for Telegram (HTML)."""
    lines = [
        f"<b>GPO: {_esc(data.get('DisplayName', 'N/A'))}</b>",
        "",
        f"ID:           <code>{_esc(data.get('Id', 'N/A'))}</code>",
        f"Статус:       {_esc(data.get('GpoStatus', 'N/A'))}",
        f"Владелец:     {_esc(data.get('Owner', 'N/A'))}",
        f"Домен:        {_esc(data.get('DomainName', 'N/A'))}",
        f"Создан:       {data.get('CreationTime', 'N/A')}",
        f"Изменён:      {data.get('ModificationTime', 'N/A')}",
    ]

    desc = data.get("Description")
    if desc:
        lines.append(f"Описание:     {_esc(desc)}")

    links = data.get("Links", [])
    if links:
        lines.append(f"\n<b>Привязан к ({len(links)}):</b>")
        for link in links[:20]:
            enabled = "Да" if link.get("Enabled") == "true" else "Нет"
            lines.append(f"  - {_esc(link.get('SOMPath', 'N/A'))} (Активен: {enabled})")
    else:
        lines.append("\nНе привязан ни к одной OU.")

    return "\n".join(lines)


def format_domain_admins(users: list, group_name: str = "Администраторы домена") -> str:
    """Format domain admins list for Telegram (HTML)."""
    if not users:
        return f"Нет участников в <b>{_esc(group_name)}</b>."

    lines = [f"<b>{_esc(group_name)} ({len(users)}):</b>", ""]

    for i, user in enumerate(users, start=1):
        status = "+" if getattr(user, "enabled", True) else "-"
        name = getattr(user, "name", "N/A")
        sam = getattr(user, "sam_account_name", "N/A")
        lines.append(f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}")

    return "\n".join(lines)


def _esc(text: str | None) -> str:
    """Escape HTML special chars for Telegram HTML parse mode."""
    if text is None:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
