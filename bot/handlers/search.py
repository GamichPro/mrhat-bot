"""
/search handler with pagination and session lookup.
Supports Russian names (GivenName, Surname, DisplayName).
"""

from __future__ import annotations

import hashlib

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import DOMAINS
from bot.models.schemas import GroupInfo, GPOInfo
from bot.services.ad_service import ADService
from bot.utils.helpers import format_operation_error, require_domain, resolve_domains, _esc, validate_username
from bot.utils.telegram import safe_edit_text

router = Router(name="search")

ad = ADService()

PAGE_SIZE = 10
FIND_PAGE_SIZE = 8


def _group_hash(name: str) -> str:
    """8-char hex hash of group name for compact callback_data."""
    return hashlib.md5(name.encode()).hexdigest()[:8]


def _format_search_page(users: list, page: int, total: int, query: str) -> str:
    """Format one page of search results."""
    start = page * PAGE_SIZE
    end = min(start + PAGE_SIZE, len(users))
    page_users = users[start:end]
    total_pages = (total + PAGE_SIZE - 1) // PAGE_SIZE

    lines = [f"<b>Поиск: \"{_esc(query)}\" (найдено {total}, стр. {page + 1}/{total_pages}):</b>", ""]

    for i, user in enumerate(page_users, start=start + 1):
        status = "+" if user.enabled else "-"
        name = user.name or "N/A"
        sam = user.sam_account_name or "N/A"
        lines.append(
            f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}"
        )

    return "\n".join(lines)


def _build_pagination_keyboard(query: str, page: int, total: int) -> InlineKeyboardMarkup:
    """Build inline keyboard with pagination and per-user session buttons."""
    total_pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    buttons = []

    # Navigation row
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(
            text="< Назад",
            callback_data=f"srch:{query[:30]}:{page - 1}",
        ))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(
            text="Вперёд >",
            callback_data=f"srch:{query[:30]}:{page + 1}",
        ))
    if nav_row:
        buttons.append(nav_row)

    return InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None


def _format_find_users(users: list, page: int, total: int, query: str) -> str:
    total_pages = max(1, (total + FIND_PAGE_SIZE - 1) // FIND_PAGE_SIZE)
    start = page * FIND_PAGE_SIZE
    end = min(start + FIND_PAGE_SIZE, len(users))
    page_users = users[start:end]

    lines = [f"<b>Найденные пользователи</b> ({total}, стр. {page + 1}/{total_pages})", ""]
    for i, user in enumerate(page_users, start=start + 1):
        status = "+" if user.enabled else "-"
        name = user.name or "N/A"
        sam = user.sam_account_name or "N/A"
        lines.append(f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}")
    if not page_users:
        lines.append("  (ничего не найдено)")

    return "\n".join(lines)


def _format_find_groups(groups: list[GroupInfo], page: int, total: int) -> str:
    total_pages = max(1, (total + FIND_PAGE_SIZE - 1) // FIND_PAGE_SIZE)
    start = page * FIND_PAGE_SIZE
    end = min(start + FIND_PAGE_SIZE, len(groups))
    page_groups = groups[start:end]

    lines = [f"<b>Найденные группы</b> ({total}, стр. {page + 1}/{total_pages})", ""]
    for i, g in enumerate(page_groups, start=start + 1):
        desc = f" — {g.description}" if g.description else ""
        lines.append(f"  {i}. <code>{_esc(g.name)}</code>{_esc(desc)}")
    if not page_groups:
        lines.append("  (ничего не найдено)")

    return "\n".join(lines)


def _format_find_gpos(gpos: list[GPOInfo], page: int, total: int) -> str:
    total_pages = max(1, (total + FIND_PAGE_SIZE - 1) // FIND_PAGE_SIZE)
    start = page * FIND_PAGE_SIZE
    end = min(start + FIND_PAGE_SIZE, len(gpos))
    page_gpos = gpos[start:end]

    lines = [f"<b>Найденные GPO</b> ({total}, стр. {page + 1}/{total_pages})", ""]
    for i, gpo in enumerate(page_gpos, start=start + 1):
        status = gpo.gpo_status or "Unknown"
        lines.append(f"  {i}. <code>{_esc(gpo.display_name)}</code> [{_esc(status)}]")
    if not page_gpos:
        lines.append("  (ничего не найдено)")

    return "\n".join(lines)


def _build_find_keyboard(
    tab: str,
    page: int,
    query: str,
    users: list,
    groups: list[GroupInfo],
    gpos: list[GPOInfo],
) -> InlineKeyboardMarkup:
    totals = {
        "users": len(users),
        "groups": len(groups),
        "gpos": len(gpos),
    }

    rows: list[list[InlineKeyboardButton]] = []

    # Tabs row
    rows.append([
        InlineKeyboardButton(text=f"👤 Пользователи ({totals['users']})", callback_data="find:users:0"),
        InlineKeyboardButton(text=f"👥 Группы ({totals['groups']})", callback_data="find:groups:0"),
        InlineKeyboardButton(text=f"🛡️ GPO ({totals['gpos']})", callback_data="find:gpos:0"),
    ])

    # Item buttons
    if tab == "users":
        start = page * FIND_PAGE_SIZE
        end = min(start + FIND_PAGE_SIZE, len(users))
        for user in users[start:end]:
            sam = user.sam_account_name or "N/A"
            rows.append([InlineKeyboardButton(text=f"👤 {sam}", callback_data=f"uinfo:{sam}")])
    elif tab == "groups":
        start = page * FIND_PAGE_SIZE
        end = min(start + FIND_PAGE_SIZE, len(groups))
        for g in groups[start:end]:
            h = _group_hash(g.name)
            rows.append([InlineKeyboardButton(text=f"👥 {g.name}", callback_data=f"grpm:{h}:0")])

    # Pagination
    total = totals[tab]
    total_pages = max(1, (total + FIND_PAGE_SIZE - 1) // FIND_PAGE_SIZE)
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"find:{tab}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"find:{tab}:{page + 1}"))
        rows.append(nav)

    rows.append([
        InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad"),
        InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin"),
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def _render_find(tab: str, page: int, query: str, users: list, groups: list[GroupInfo], gpos: list[GPOInfo]) -> tuple[str, InlineKeyboardMarkup]:
    if tab == "groups":
        text = _format_find_groups(groups, page, len(groups))
    elif tab == "gpos":
        text = _format_find_gpos(gpos, page, len(gpos))
    else:
        text = _format_find_users(users, page, len(users), query)
        tab = "users"

    kb = _build_find_keyboard(tab, page, query, users, groups, gpos)
    return text, kb


@router.message(Command("find"))
async def cmd_find(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Universal search across users, groups, and GPOs."""
    domain = await require_domain(message, state)
    if not domain:
        return

    query = (command.args or "").strip()
    if not query:
        await message.answer(
            "Использование: <code>/find &lt;запрос&gt;</code>\n"
            "Примеры:\n"
            "  <code>/find ivanov</code>\n"
            "  <code>/find IT-Support</code>",
            parse_mode="HTML",
        )
        return

    if len(query) < 2:
        await message.answer("Запрос должен содержать минимум 2 символа.")
        return

    wait_msg = await message.answer("Ищу во всех разделах...")

    # All-domains mode: show summary per domain without action buttons
    if domain == "all":
        lines = [f"<b>Поиск по всем доменам: \"{_esc(query)}\"</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")

            users_result, users_error = await ad.search_users(query, server=d)
            if users_error or users_result is None:
                lines.append(f"  👤 Пользователи: ошибка")
            else:
                lines.append(f"  👤 Пользователи: {users_result.count}")

            groups_result, groups_error = await ad.search_groups(query, server=d)
            if groups_error or groups_result is None:
                lines.append(f"  👥 Группы: ошибка")
            else:
                lines.append(f"  👥 Группы: {groups_result.count}")

            gpo_result, gpo_error = await ad.get_gpo_list(server=d)
            if gpo_error or gpo_result is None:
                lines.append(f"  🛡️ GPO: ошибка")
            else:
                q = query.lower()
                gpos = [g for g in gpo_result.gpos if q in (g.display_name or "").lower()]
                lines.append(f"  🛡️ GPO: {len(gpos)}")

            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines), parse_mode="HTML")
        return

    users: list = []
    groups: list[GroupInfo] = []
    gpos: list[GPOInfo] = []
    errors: list[str] = []

    users_result, users_error = await ad.search_users(query, server=domain)
    if users_error or users_result is None:
        if users_error:
            errors.append(users_error)
    else:
        users = users_result.users

    groups_result, groups_error = await ad.search_groups(query, server=domain)
    if groups_error or groups_result is None:
        if groups_error:
            errors.append(groups_error)
    else:
        groups = groups_result.groups

    gpo_result, gpo_error = await ad.get_gpo_list(server=domain)
    if gpo_error or gpo_result is None:
        if gpo_error:
            errors.append(gpo_error)
    else:
        q = query.lower()
        gpos = [g for g in gpo_result.gpos if q in (g.display_name or "").lower()]

    if not users and not groups and not gpos:
        if errors:
            await safe_edit_text(wait_msg, format_operation_error("find", "; ".join(errors)), parse_mode="HTML")
        else:
            await safe_edit_text(wait_msg, "Ничего не найдено.")
        return

    # Cache group hashes for group callbacks
    cache: dict[str, str] = {}
    for g in groups:
        cache[_group_hash(g.name)] = g.name
    await state.update_data(groups_cache=cache)

    await state.update_data(
        find_query=query,
        find_users=users,
        find_groups=groups,
        find_gpos=gpos,
        find_tab=None,
        find_page=0,
    )

    if users:
        tab = "users"
    elif groups:
        tab = "groups"
    else:
        tab = "gpos"

    await state.update_data(find_tab=tab, find_page=0)

    text, kb = _render_find(tab, 0, query, users, groups, gpos)
    await safe_edit_text(wait_msg, text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("find:"))
async def callback_find_tab(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Неверный запрос.", show_alert=True)
        return

    tab = parts[1]
    try:
        page = int(parts[2])
    except ValueError:
        await callback.answer("Неверная страница.", show_alert=True)
        return

    data = await state.get_data()
    query = data.get("find_query", "")
    users = data.get("find_users", [])
    groups = data.get("find_groups", [])
    gpos = data.get("find_gpos", [])

    await callback.answer()

    await state.update_data(find_tab=tab, find_page=page)

    text, kb = _render_find(tab, page, query, users, groups, gpos)
    await safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=kb)


@router.message(Command("search"))
async def cmd_search(message: Message, command: CommandObject, state: FSMContext) -> None:
    """
    Search AD users by name, login, or Russian first/last name.
    Usage: /search <query>
    """
    domain = await require_domain(message, state)
    if not domain:
        return

    query = (command.args or "").strip()
    if not query:
        await message.answer(
            "Использование: <code>/search &lt;запрос&gt;</code>\n"
            "Примеры:\n"
            "  <code>/search ivanov</code>\n"
            "  <code>/search Алексеев</code>\n"
            "  <code>/search Максим</code>",
            parse_mode="HTML",
        )
        return

    if len(query) < 2:
        await message.answer("Запрос должен содержать минимум 2 символа.")
        return

    wait_msg = await message.answer("Поиск...")

    if domain == "all":
        lines = [f"<b>Поиск по всем доменам: \"{_esc(query)}\"</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            result, error = await ad.search_users(query, server=d)
            if error or result is None:
                lines.append("  (ошибка поиска)")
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

    result, error = await ad.search_users(query, server=domain)

    if error:
        await safe_edit_text(wait_msg, 
            format_operation_error("search", error),
            parse_mode="HTML",
        )
        return

    assert result is not None
    if result.count == 0:
        await safe_edit_text(wait_msg, "Пользователи не найдены.")
        return

    text = _format_search_page(result.users, 0, result.count, query)
    keyboard = _build_pagination_keyboard(query, 0, result.count)

    await safe_edit_text(wait_msg, text, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data.startswith("srch:"))
async def callback_search_page(callback: CallbackQuery, state: FSMContext) -> None:
    """Handle pagination for search results."""
    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Неверный запрос.", show_alert=True)
        return

    query = parts[1]
    try:
        page = int(parts[2])
    except ValueError:
        await callback.answer("Неверная страница.", show_alert=True)
        return

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    result, error = await ad.search_users(query, server=domain)
    if error or result is None:
        await safe_edit_text(callback.message, 
            format_operation_error("search", error or "Unknown error"),
            parse_mode="HTML",
        )
        return

    text = _format_search_page(result.users, page, result.count, query)
    keyboard = _build_pagination_keyboard(query, page, result.count)

    await safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=keyboard)


# ── /sessions ─────────────────────────────────────────────────


@router.message(Command("sessions"))
async def cmd_sessions(message: Message, command: CommandObject, state: FSMContext) -> None:
    """
    Show active sessions for a user (which PCs they're logged into).
    Usage: /sessions <login>
    """
    domain = await require_domain(message, state)
    if not domain:
        return

    username = (command.args or "").strip()
    if not username:
        await message.answer(
            "Использование: <code>/sessions &lt;логин&gt;</code>\n"
            "Пример: <code>/sessions jsmith</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(username):
        await message.answer("Неверный логин. Используйте только латиницу, цифры и .-_")
        return

    wait_msg = await message.answer(f"Поиск сессий для {username}... (может занять время)")

    if domain == "all":
        lines = [f"<b>Сессии {_esc(username)} (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            data, error = await ad.get_user_sessions(username, server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or data is None:
                lines.append("  (ошибка получения сессий)")
                lines.append("")
                continue
            sessions = data.get("Sessions", [])
            user_name = data.get("UserName", username)
            if not sessions:
                lines.append(f"  Активных сессий не найдено для {_esc(user_name)}")
                lines.append("")
                continue
            for i, s in enumerate(sessions, 1):
                computer = s.get("Computer", "N/A")
                source_ip = s.get("SourceIP", "")
                logon_type = s.get("LogonType", "N/A")
                logon_time = s.get("LogonTime", "N/A")
                state_val = s.get("State", "N/A")
                lines.append(f"  {i}. <code>{_esc(computer)}</code>")
                line2 = f"     Тип: {_esc(logon_type)} | Статус: {_esc(state_val)}"
                if source_ip and source_ip != "N/A":
                    line2 += f" | IP: {_esc(source_ip)}"
                lines.append(line2)
                if logon_time and logon_time != "N/A":
                    lines.append(f"     Вход: {_esc(logon_time)}")
                lines.append("")
            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        text = "\n".join(lines)
        if len(text) > 4000:
            text = text[:4000] + "\n..."
        await safe_edit_text(wait_msg, text, parse_mode="HTML")
        return

    data, error = await ad.get_user_sessions(username, server=domain)
    if error:
        await safe_edit_text(wait_msg, 
            format_operation_error("sessions", error),
            parse_mode="HTML",
        )
        return

    assert data is not None
    sessions = data.get("Sessions", [])
    user_name = data.get("UserName", username)

    if not sessions:
        await safe_edit_text(wait_msg, 
            f"<b>Сессии {_esc(user_name)} ({_esc(username)}):</b>\n\n"
            "Активных сессий не найдено.",
            parse_mode="HTML",
        )
        return

    lines = [
        f"<b>Сессии {_esc(user_name)} ({_esc(username)}):</b>",
        f"Найдено: {len(sessions)}",
        "",
    ]
    for i, s in enumerate(sessions, 1):
        computer = s.get("Computer", "N/A")
        source_ip = s.get("SourceIP", "")
        logon_type = s.get("LogonType", "N/A")
        logon_time = s.get("LogonTime", "N/A")
        state_val = s.get("State", "N/A")
        lines.append(f"  {i}. <code>{_esc(computer)}</code>")
        line2 = f"     Тип: {_esc(logon_type)} | Статус: {_esc(state_val)}"
        if source_ip and source_ip != "N/A":
            line2 += f" | IP: {_esc(source_ip)}"
        lines.append(line2)
        if logon_time and logon_time != "N/A":
            lines.append(f"     Вход: {_esc(logon_time)}")
        lines.append("")

    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:4000] + "\n..."
    await safe_edit_text(wait_msg, text, parse_mode="HTML")
