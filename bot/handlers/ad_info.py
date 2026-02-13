"""
AD information handlers: /allusers, /domainadmins, /gpolist, /gpoinfo.
With inline pagination buttons.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import DOMAINS
from bot.services.ad_service import ADService
from bot.utils.helpers import (
    format_domain_admins,
    format_gpo_info,
    format_gpo_list,
    format_operation_error,
    require_domain,
    resolve_domains,
    _esc,
)
from bot.utils.telegram import safe_edit_text

router = Router(name="ad_info")

ad = ADService()

PAGE_SIZE = 10


# ── Pagination helpers ────────────────────────────────────────


def _format_users_page(users: list, page: int, total: int, title: str) -> str:
    """Format one page of user list."""
    start = page * PAGE_SIZE
    end = min(start + PAGE_SIZE, len(users))
    page_users = users[start:end]
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)

    lines = [f"<b>{_esc(title)} ({total}, стр. {page + 1}/{total_pages}):</b>", ""]

    for i, user in enumerate(page_users, start=start + 1):
        status = "+" if user.enabled else "-"
        name = user.name or "N/A"
        sam = user.sam_account_name or "N/A"
        lines.append(
            f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}"
        )

    return "\n".join(lines)


def _pagination_kb(prefix: str, page: int, total: int) -> InlineKeyboardMarkup | None:
    """Build prev/next buttons with menu back."""
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    rows: list[list[InlineKeyboardButton]] = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="< Назад", callback_data=f"{prefix}:{page - 1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="Вперёд >", callback_data=f"{prefix}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ── /allusers ─────────────────────────────────────────────────


@router.message(Command("allusers"))
async def cmd_all_users(message: Message, command: CommandObject, state: FSMContext) -> None:
    """List all AD users with pagination."""
    domain = await require_domain(message, state)
    if not domain:
        return

    wait_msg = await message.answer("Загрузка пользователей...")

    if domain == "all":
        lines = ["<b>Все пользователи AD (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            result, error = await ad.get_all_users(limit=200, server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or result is None:
                lines.append("  (ошибка получения списка)")
                lines.append("")
                continue
            if result.count == 0:
                lines.append("  (пользователи не найдены)")
            else:
                page_users = result.users[:PAGE_SIZE]
                for i, user in enumerate(page_users, start=1):
                    status = "+" if user.enabled else "-"
                    name = user.name or "N/A"
                    sam = user.sam_account_name or "N/A"
                    lines.append(f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}")
                if result.count > PAGE_SIZE:
                    lines.append(f"  ... и ещё {result.count - PAGE_SIZE}")
            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines), parse_mode="HTML")
        return

    result, error = await ad.get_all_users(limit=500, server=domain)
    if error:
        await safe_edit_text(wait_msg, format_operation_error("список пользователей", error), parse_mode="HTML")
        return

    assert result is not None
    if result.count == 0:
        await safe_edit_text(wait_msg, "Пользователи не найдены.")
        return

    text = _format_users_page(result.users, 0, result.count, "Все пользователи AD")
    kb = _pagination_kb("allusr", 0, result.count)
    await safe_edit_text(wait_msg, text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("allusr:"))
async def callback_allusers_page(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 2:
        await callback.answer("Неверный запрос.", show_alert=True)
        return
    try:
        page = int(parts[1])
    except ValueError:
        await callback.answer("Неверная страница.", show_alert=True)
        return

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    result, error = await ad.get_all_users(limit=500, server=domain)
    if error or result is None:
        await safe_edit_text(callback.message, format_operation_error("список пользователей", error or ""), parse_mode="HTML")
        return

    text = _format_users_page(result.users, page, result.count, "Все пользователи AD")
    kb = _pagination_kb("allusr", page, result.count)
    await safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=kb)


# ── /domainadmins ─────────────────────────────────────────────


@router.message(Command("domainadmins"))
async def cmd_domain_admins(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Show Domain Admins members."""
    domain = await require_domain(message, state)
    if not domain:
        return

    group_name = (command.args or "").strip() or "Администраторы домена"

    wait_msg = await message.answer(f"Загрузка {group_name}...")

    if domain == "all":
        lines = [f"<b>{_esc(group_name)} (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            result, error = await ad.get_domain_admins(group_name=group_name, server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or result is None:
                lines.append("  (ошибка получения списка)")
                lines.append("")
                continue
            if result.count == 0:
                lines.append("  (пусто)")
            else:
                for i, user in enumerate(result.users[:30], start=1):
                    status = "+" if user.enabled else "-"
                    name = user.name or "N/A"
                    sam = user.sam_account_name or "N/A"
                    lines.append(f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}")
                if result.count > 30:
                    lines.append(f"  ... и ещё {result.count - 30}")
            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines), parse_mode="HTML")
        return

    result, error = await ad.get_domain_admins(group_name=group_name, server=domain)
    if error:
        await safe_edit_text(wait_msg, format_operation_error("администраторы домена", error), parse_mode="HTML")
        return

    assert result is not None
    if result.count == 0:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
        ])
        await safe_edit_text(wait_msg, f"Нет участников в <b>{_esc(group_name)}</b>.", parse_mode="HTML", reply_markup=kb)
        return

    text = format_domain_admins(result.users, group_name)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(wait_msg, text, parse_mode="HTML", reply_markup=kb)


# ── /gpolist ──────────────────────────────────────────────────


@router.message(Command("gpolist"))
async def cmd_gpo_list(message: Message, state: FSMContext) -> None:
    """List all Group Policy Objects."""
    domain = await require_domain(message, state)
    if not domain:
        return

    wait_msg = await message.answer("Загрузка списка GPO...")

    if domain == "all":
        lines = ["<b>GPO (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            result, error = await ad.get_gpo_list(server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or result is None:
                lines.append("  (ошибка получения списка)")
                lines.append("")
                continue
            text = format_gpo_list(result)
            lines.append(text)
            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines)[:4000], parse_mode="HTML")
        if len("\n".join(lines)) > 4000:
            await message.answer("(Список большой, используйте /domain для конкретного домена)")
        return

    result, error = await ad.get_gpo_list(server=domain)
    if error:
        await safe_edit_text(wait_msg, format_operation_error("список GPO", error), parse_mode="HTML")
        return

    assert result is not None
    text = format_gpo_list(result)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
    ])
    if len(text) > 4000:
        parts = _split_text(text, 4000)
        await safe_edit_text(wait_msg, parts[0], parse_mode="HTML")
        for part in parts[1:]:
            await message.answer(part, parse_mode="HTML")
        # Add menu button to last message
        await message.answer("—", reply_markup=kb)
    else:
        await safe_edit_text(wait_msg, text, parse_mode="HTML", reply_markup=kb)


# ── /gpoinfo ─────────────────────────────────────────────────


@router.message(Command("gpoinfo"))
async def cmd_gpo_info(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Show detailed GPO info. Usage: /gpoinfo <GPO Name>"""
    domain = await require_domain(message, state)
    if not domain:
        return

    gpo_name = (command.args or "").strip()
    if not gpo_name:
        await message.answer(
            "Использование: <code>/gpoinfo &lt;Имя GPO&gt;</code>\n"
            "Пример: <code>/gpoinfo Default Domain Policy</code>",
            parse_mode="HTML",
        )
        return

    wait_msg = await message.answer("Загрузка информации о GPO...")

    if domain == "all":
        lines = [f"<b>GPO: {_esc(gpo_name)} (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            data, error = await ad.get_gpo_info(gpo_name, server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or data is None:
                lines.append("  (не найдено или ошибка)")
                lines.append("")
                continue
            lines.append(format_gpo_info(data))
            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines)[:4000], parse_mode="HTML")
        return

    data, error = await ad.get_gpo_info(gpo_name, server=domain)
    if error:
        await safe_edit_text(wait_msg, format_operation_error("информация GPO", error), parse_mode="HTML")
        return

    assert data is not None
    text = format_gpo_info(data)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(wait_msg, text, parse_mode="HTML", reply_markup=kb)


# ── Utilities ─────────────────────────────────────────────────


def _split_text(text: str, max_len: int = 4000) -> list[str]:
    parts = []
    lines = text.split("\n")
    current = ""
    for line in lines:
        if len(current) + len(line) + 1 > max_len:
            parts.append(current)
            current = line
        else:
            current = current + "\n" + line if current else line
    if current:
        parts.append(current)
    return parts
