"""
Server management handlers: /servers, reboot, event viewer, remote console.

Navigation: domain servers list -> server actions -> reboot/events/console.
"""

from __future__ import annotations

import hashlib
from math import ceil

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import DOMAINS, settings


# ── FSM for remote console ──────────────────────────────────────


class RemoteConsoleFSM(StatesGroup):
    waiting_command = State()
    confirm_command = State()

from bot.services.ad_service import ADService
from bot.services.audit_log import log_user_action
from bot.services.audit_notifier import notify_admin_action
from bot.utils.helpers import (
    _esc,
    format_operation_error,
    format_operation_success,
    require_domain,
)
from bot.utils.telegram import safe_edit_text

router = Router(name="server_management")

ad = ADService()

SERVERS_PER_PAGE = 8
EVENTS_PER_PAGE = 10
USERS_PER_PAGE = 15


# ── Helpers ─────────────────────────────────────────────────────


def _srv_hash(name: str) -> str:
    """8-char hex hash of server name for compact callback_data."""
    return hashlib.md5(name.encode()).hexdigest()[:8]


def _resolve_server(state_data: dict, hash8: str) -> str | None:
    """Look up full server name from hash in FSM cache."""
    cache: dict[str, str] = state_data.get("servers_cache", {})
    return cache.get(hash8)


def _status_icon(online: bool) -> str:
    return "ON" if online else "OFF"


def _domain_line(domain: str | None) -> str:
    if not domain:
        return "Домен: <i>не выбран</i>"
    if domain in DOMAINS:
        label = DOMAINS[domain]["label"]
        return f"Домен: <b>{label}</b> (<code>{domain}</code>)"
    return f"Домен: <b>{_esc(domain)}</b>"


def _section_header(title: str, domain: str | None) -> str:
    return f"<b>{_esc(title)}</b>\n{_domain_line(domain)}"


def _build_servers_text(servers: list, page: int, domain: str) -> str:
    """Format paginated server list."""
    total = len(servers)
    total_pages = max(1, ceil(total / SERVERS_PER_PAGE))
    start = page * SERVERS_PER_PAGE
    end = start + SERVERS_PER_PAGE
    page_servers = servers[start:end]

    lines = [
        _section_header(
            f"Серверы ({total}, стр. {page + 1}/{total_pages})",
            domain,
        ),
        "",
    ]

    for i, s in enumerate(page_servers, start=start + 1):
        name = s.get("Name", "?")
        os_name = s.get("OperatingSystem", "")
        ip = s.get("IPv4Address", "")
        online = s.get("Online", False)
        status = _status_icon(online)
        desc = s.get("Description", "") or ""

        line = f"  {i}. [{status}] <code>{_esc(name)}</code>"
        if ip:
            line += f" ({_esc(ip)})"
        if os_name:
            line += f"\n      {_esc(os_name)}"
        if desc:
            line += f" - {_esc(desc)}"
        lines.append(line)

    if not page_servers:
        lines.append("  (серверы не найдены)")

    return "\n".join(lines)


def _build_servers_kb(servers: list, page: int) -> InlineKeyboardMarkup:
    """Inline keyboard for server list."""
    total = len(servers)
    total_pages = max(1, ceil(total / SERVERS_PER_PAGE))
    start = page * SERVERS_PER_PAGE
    end = start + SERVERS_PER_PAGE
    page_servers = servers[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    # Server buttons (2 per row)
    row: list[InlineKeyboardButton] = []
    for s in page_servers:
        name = s.get("Name", "?")
        h = _srv_hash(name)
        online = s.get("Online", False)
        icon = _status_icon(online)
        row.append(InlineKeyboardButton(
            text=f"[{icon}] {name}",
            callback_data=f"srv:{h}",
        ))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    # Pagination
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀ Назад", callback_data=f"srvp:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="Вперёд ▶", callback_data=f"srvp:{page + 1}"))
        rows.append(nav)

    # Menu back button
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def _build_server_actions_kb(server_name: str) -> InlineKeyboardMarkup:
    """Actions for a specific server."""
    h = _srv_hash(server_name)
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Пользователи", callback_data=f"srvus:{h}:0"),
            InlineKeyboardButton(text="Events (журнал)", callback_data=f"srvev:{h}:0"),
        ],
        [
            InlineKeyboardButton(text="Служба печати", callback_data=f"srvsp:{h}"),
            InlineKeyboardButton(text="Консоль", callback_data=f"srvcon:{h}"),
        ],
        [
            InlineKeyboardButton(text="Перезагрузить", callback_data=f"srvrb:{h}"),
        ],
        [
            InlineKeyboardButton(text="← К списку серверов", callback_data="srvp:0"),
        ],
    ])


def _build_events_text(computer_name: str, events: list, page: int, domain: str | None) -> str:
    """Format paginated event list."""
    total = len(events)
    total_pages = max(1, ceil(total / EVENTS_PER_PAGE))
    start = page * EVENTS_PER_PAGE
    end = start + EVENTS_PER_PAGE
    page_events = events[start:end]

    lines = [
        _section_header(
            f"События: {computer_name} ({total}, стр. {page + 1}/{total_pages})",
            domain,
        ),
        "",
    ]

    if not page_events:
        lines.append("  (нет событий)")
    else:
        for e in page_events:
            eid = e.get("Id", "?")
            level = e.get("Level", "?")
            log = e.get("LogName", "?")
            time = e.get("TimeCreated", "?")
            source = e.get("Source", "?")
            msg = e.get("Message", "")
            critical = e.get("IsCritical", False)

            marker = "(!)" if critical else "   "
            lines.append(
                f"{marker} <b>[{eid}]</b> {_esc(level)} | {_esc(log)}\n"
                f"      {_esc(time)} | {_esc(source)}\n"
                f"      {_esc(msg[:150])}"
            )
            lines.append("")

    return "\n".join(lines)


def _build_events_kb(server_name: str, events: list, page: int) -> InlineKeyboardMarkup:
    """Keyboard for events pagination."""
    h = _srv_hash(server_name)
    total = len(events)
    total_pages = max(1, ceil(total / EVENTS_PER_PAGE))

    rows: list[list[InlineKeyboardButton]] = []

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"srvev:{h}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"srvev:{h}:{page + 1}"))
        rows.append(nav)

    rows.append([
        InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{h}"),
    ])
    rows.append([
        InlineKeyboardButton(text="← К списку серверов", callback_data="srvp:0"),
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


# ── /servers command ────────────────────────────────────────────


@router.message(Command("servers"))
async def cmd_servers(message: Message, command: CommandObject, state: FSMContext) -> None:
    """List servers in the selected domain."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    wait_msg = await message.answer(f"Загрузка серверов {domain}...")

    data, error = await ad.get_servers(server=domain)
    if error or data is None:
        await safe_edit_text(wait_msg, 
            format_operation_error("список серверов", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    servers = data.get("Servers", [])
    if not servers:
        await safe_edit_text(wait_msg, "Серверы не найдены.", parse_mode="HTML")
        return

    # Cache server names
    cache: dict[str, str] = {}
    for s in servers:
        name = s.get("Name", "")
        if name:
            cache[_srv_hash(name)] = name
    await state.update_data(servers_cache=cache, servers_data=servers)

    await safe_edit_text(wait_msg, 
        _build_servers_text(servers, page=0, domain=domain),
        parse_mode="HTML",
        reply_markup=_build_servers_kb(servers, page=0),
    )


# ── Pagination: server list ────────────────────────────────────


@router.callback_query(F.data.regexp(r"^srvp:(\d+)$"))
async def callback_servers_page(callback: CallbackQuery, state: FSMContext) -> None:
    """Paginate server list."""
    page = int((callback.data or "").split(":")[1])
    await callback.answer()

    data = await state.get_data()
    servers = data.get("servers_data")
    domain = data.get("domain", "")

    if not servers:
        result, error = await ad.get_servers(server=domain)
        if error or result is None:
            await callback.answer("Ошибка загрузки серверов.", show_alert=True)
            return
        servers = result.get("Servers", [])
        cache: dict[str, str] = {}
        for s in servers:
            name = s.get("Name", "")
            if name:
                cache[_srv_hash(name)] = name
        await state.update_data(servers_cache=cache, servers_data=servers)

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_servers_text(servers, page=page, domain=domain),
        parse_mode="HTML",
        reply_markup=_build_servers_kb(servers, page=page),
    )


# ── Server detail view ─────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^srv:[a-f0-9]{8}$"))
async def callback_server_detail(callback: CallbackQuery, state: FSMContext) -> None:
    """Show server actions."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    # Find server info from cached data
    servers = data.get("servers_data", [])
    info = next((s for s in servers if s.get("Name") == server_name), {})

    online = info.get("Online", False)
    ip = info.get("IPv4Address", "N/A")
    os_name = info.get("OperatingSystem", "N/A")
    last_logon = info.get("LastLogonDate", "N/A")
    desc = info.get("Description", "") or ""

    domain = data.get("domain")
    text = (
        f"<b>Сервер: {_esc(server_name)}</b>\n"
        f"{_domain_line(domain)}\n\n"
        f"Статус:  {_status_icon(online)}\n"
        f"IP:      <code>{_esc(ip)}</code>\n"
        f"ОС:      {_esc(os_name)}\n"
        f"Вход:    {_esc(last_logon)}\n"
    )
    if desc:
        text += f"Описание: {_esc(desc)}\n"

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=_build_server_actions_kb(server_name),
    )


# ── Server connected users ─────────────────────────────────────


@router.callback_query(F.data.regexp(r"^srvus:[a-f0-9]{8}:\d+$"))
async def callback_server_users(callback: CallbackQuery, state: FSMContext) -> None:
    """Show connected users on a server."""
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    page = int(parts[2])
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    if page == 0:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"Загрузка пользователей {_esc(server_name)}...",
            parse_mode="HTML",
        )

    domain = data.get("domain")
    users_data, error = await ad.get_server_users(server_name, server=domain)
    if error or users_data is None:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("пользователи сервера", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{hash8}")],
            ]),
        )
        return

    sessions = users_data.get("Sessions", [])
    total = len(sessions)
    total_pages = max(1, ceil(total / USERS_PER_PAGE))
    start = page * USERS_PER_PAGE
    end = start + USERS_PER_PAGE
    page_sessions = sessions[start:end]

    # Cache usernames for disconnect
    users_cache: dict[str, str] = data.get("srv_users_cache", {})

    lines = [
        _section_header(
            f"Пользователи: {server_name} ({total}, стр. {page + 1}/{total_pages})",
            domain,
        ),
        "",
    ]
    if not page_sessions:
        lines.append("  (нет подключённых пользователей)")
    else:
        for i, s in enumerate(page_sessions, start=start + 1):
            username = s.get("Username", "?")
            session_type = s.get("Session", "")
            state_str = s.get("State", "")
            idle = s.get("IdleTime", "")
            logon = s.get("LogonTime", "")

            # Cache username hash
            u_hash = hashlib.md5(username.encode()).hexdigest()[:6]
            users_cache[u_hash] = username

            line = f"  {i}. <code>{_esc(username)}</code>"
            if session_type:
                line += f" [{_esc(session_type)}]"
            if state_str:
                line += f" - {_esc(state_str)}"
            if idle and idle != ".":
                line += f" (простой: {_esc(idle)})"
            if logon:
                line += f"\n      Вход: {_esc(logon)}"
            lines.append(line)

    await state.update_data(srv_users_cache=users_cache)

    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:4000] + "\n..."

    # Keyboard: disconnect buttons per user (2 per row)
    rows: list[list[InlineKeyboardButton]] = []
    if page_sessions:
        dc_row: list[InlineKeyboardButton] = []
        for s in page_sessions:
            username = s.get("Username", "?")
            u_hash = hashlib.md5(username.encode()).hexdigest()[:6]
            dc_row.append(InlineKeyboardButton(
                text=f"X {username[:12]}",
                callback_data=f"srvdc:{hash8}:{u_hash}",
            ))
            if len(dc_row) == 2:
                rows.append(dc_row)
                dc_row = []
        if dc_row:
            rows.append(dc_row)

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"srvus:{hash8}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"srvus:{hash8}:{page + 1}"))
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{hash8}")])
    rows.append([InlineKeyboardButton(text="← К списку серверов", callback_data="srvp:0")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


# ── Disconnect user from server ───────────────────────────────


@router.callback_query(F.data.regexp(r"^srvdc:[a-f0-9]{8}:[a-f0-9]{6}$"))
async def callback_disconnect_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Ask for disconnect confirmation."""
    parts = (callback.data or "").split(":")
    srv_hash = parts[1]
    user_hash = parts[2]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, srv_hash)
    users_cache: dict[str, str] = data.get("srv_users_cache", {})
    username = users_cache.get(user_hash)

    if not server_name or not username:
        await callback.answer("Данные не найдены в кэше.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Да, отключить",
                callback_data=f"srvdc_ok:{srv_hash}:{user_hash}",
            ),
            InlineKeyboardButton(
                text="Отмена",
                callback_data=f"srvus:{srv_hash}:0",
            ),
        ],
    ])

    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Отключить <b>{_esc(username)}</b> от сервера <b>{_esc(server_name)}</b>?\n"
        f"{_domain_line(domain)}\n\n"
        "Сессия пользователя будет завершена.",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^srvdc_ok:[a-f0-9]{8}:[a-f0-9]{6}$"))
async def callback_disconnect_execute(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute user disconnect."""
    parts = (callback.data or "").split(":")
    srv_hash = parts[1]
    user_hash = parts[2]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, srv_hash)
    users_cache: dict[str, str] = data.get("srv_users_cache", {})
    username = users_cache.get(user_hash)

    if not server_name or not username:
        await callback.answer("Данные не найдены в кэше.", show_alert=True)
        return

    domain = data.get("domain")
    result = await ad.disconnect_user(server_name, username, server=domain)

    if result.success:
        text = format_operation_success(
            f"Пользователь <b>{_esc(username)}</b> отключён от <b>{_esc(server_name)}</b>",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_disconnect",
            f"server={server_name} user={username}",
            True,
            None,
            None,
        )
    else:
        text = format_operation_error("отключение", result.error or "Неизвестная ошибка")
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_disconnect",
            f"server={server_name} user={username}",
            False,
            result.error,
            None,
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Пользователи", callback_data=f"srvus:{srv_hash}:0")],
        [InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{srv_hash}")],
    ])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── Server events ──────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^srvev:[a-f0-9]{8}:\d+$"))
async def callback_server_events(callback: CallbackQuery, state: FSMContext) -> None:
    """Show server events with pagination."""
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    page = int(parts[2])
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    # Fetch events (re-fetch on each page for simplicity — events change)
    if page == 0:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"Загрузка событий {_esc(server_name)}...",
            parse_mode="HTML",
        )

    domain = data.get("domain")
    events_data, error = await ad.get_events(server_name, server=domain)
    if error or events_data is None:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("события сервера", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    events = events_data.get("Events", [])

    text = _build_events_text(server_name, events, page, domain)
    # Telegram limit
    if len(text) > 4000:
        text = text[:4000] + "\n..."

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=_build_events_kb(server_name, events, page),
    )


# ── Spooler restart confirmation ───────────────────────────────


@router.callback_query(F.data.regexp(r"^srvsp:[a-f0-9]{8}$"))
async def callback_spooler_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Ask for Print Spooler restart confirmation."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Да, перезапустить",
                callback_data=f"srvsp_ok:{hash8}",
            ),
            InlineKeyboardButton(
                text="Отмена",
                callback_data=f"srv:{hash8}",
            ),
        ],
    ])

    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Перезапустить службу печати (Spooler) на <b>{_esc(server_name)}</b>?\n"
        f"{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^srvsp_ok:[a-f0-9]{8}$"))
async def callback_spooler_execute(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute Print Spooler restart."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    # Show loading message first
    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Перезапуск службы печати на <b>{_esc(server_name)}</b>...\n"
        f"{_domain_line(domain)}",
        parse_mode="HTML",
    )

    result = await ad.restart_spooler(server_name, server=domain)

    if result.success:
        status = (result.data or {}).get("Status", "")
        msg = f"Служба печати перезапущена на <b>{_esc(server_name)}</b>"
        if status:
            msg += f"\nСтатус: {_esc(status)}"
        text = format_operation_success(msg)
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Перезапуск службы печати",
            f"Сервер: {server_name}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_spooler_restart",
            f"server={server_name}",
            True,
            None,
            None,
        )
    else:
        text = format_operation_error("перезапуск службы печати", result.error or "Неизвестная ошибка")
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_spooler_restart",
            f"server={server_name}",
            False,
            result.error,
            None,
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{hash8}")],
        [InlineKeyboardButton(text="← К списку серверов", callback_data="srvp:0")],
    ])

    try:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            text,
            parse_mode="HTML",
            reply_markup=kb,
        )
    except Exception:
        # If edit fails, send as new message
        await callback.message.answer(text, parse_mode="HTML", reply_markup=kb)  # type: ignore[union-attr]


# ── Reboot confirmation ────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^srvrb:[a-f0-9]{8}$"))
async def callback_reboot_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Ask for reboot confirmation."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Да, перезагрузить",
                callback_data=f"srvrb_ok:{hash8}",
            ),
            InlineKeyboardButton(
                text="Отмена",
                callback_data=f"srv:{hash8}",
            ),
        ],
    ])

    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Вы уверены, что хотите перезагрузить <b>{_esc(server_name)}</b>?\n"
        f"{_domain_line(domain)}\n\n"
        "Это действие немедленно перезагрузит сервер!",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^srvrb_ok:[a-f0-9]{8}$"))
async def callback_reboot_execute(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute server reboot."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    domain = data.get("domain")
    result = await ad.restart_server(server_name, server=domain)

    if result.success:
        text = format_operation_success(
            f"Команда перезагрузки отправлена на <b>{_esc(server_name)}</b>",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Перезагрузка сервера",
            f"Сервер: {server_name}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_reboot",
            f"server={server_name}",
            True,
            None,
            None,
        )
    else:
        text = format_operation_error("перезагрузка", result.error or "Неизвестная ошибка")
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_reboot",
            f"server={server_name}",
            False,
            result.error,
            None,
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{hash8}")],
        [InlineKeyboardButton(text="← К списку серверов", callback_data="srvp:0")],
    ])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── Remote Console ─────────────────────────────────────────────


def _build_console_kb(server_hash: str) -> InlineKeyboardMarkup:
    """Build console keyboard."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Выйти из консоли", callback_data=f"conexit:{server_hash}")],
    ])


def _is_remote_command_allowed(cmd: str) -> bool:
    allowlist = settings.bot.allowed_remote_commands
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


def _build_console_confirm_kb(server_hash: str) -> InlineKeyboardMarkup:
    """Build confirmation keyboard for console commands."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Выполнить", callback_data=f"conrun:{server_hash}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"concancel:{server_hash}"),
        ],
        [InlineKeyboardButton(text="Выйти из консоли", callback_data=f"conexit:{server_hash}")],
    ])


@router.callback_query(F.data.regexp(r"^srvcon:[a-f0-9]{8}$"))
async def callback_console_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Start remote console session."""
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer("Доступ запрещён. Только суперадмин.", show_alert=True)
        return

    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден в кэше.", show_alert=True)
        return

    # Save console session info
    await state.update_data(console_server=server_name, console_hash=hash8)
    await state.set_state(RemoteConsoleFSM.waiting_command)

    domain = data.get("domain")
    text = (
        f"<b>Консоль: {_esc(server_name)}</b>\n"
        f"{_domain_line(domain)}\n\n"
        "Введите команду PowerShell для выполнения на сервере.\n\n"
        "<i>Для выхода нажмите кнопку или введите</i> <code>/exit</code>"
    )

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=_build_console_kb(hash8),
    )


@router.message(RemoteConsoleFSM.waiting_command)
async def fsm_console_command(message: Message, state: FSMContext) -> None:
    """Handle command input in console mode."""
    user_id = message.from_user.id if message.from_user else 0
    if not settings.is_superadmin(user_id):
        data = await state.get_data()
        domain = data.get("domain")
        await state.set_state(None)
        if domain:
            await state.update_data(domain=domain)
        await message.answer("Доступ запрещён. Только суперадмин может использовать консоль.")
        return

    command = (message.text or "").strip()

    # Handle exit
    if command.lower() in ("/exit", "/cancel", "exit", "quit"):
        data = await state.get_data()
        hash8 = data.get("console_hash", "")
        server_name = data.get("console_server", "")
        domain = data.get("domain")

        await state.set_state(None)
        # Keep domain in state
        await state.update_data(domain=domain)

        if server_name and hash8:
            await message.answer(
                f"Консоль <b>{_esc(server_name)}</b> закрыта.",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{hash8}")],
                ]),
            )
        else:
            await message.answer("Консоль закрыта.")
        return

    # Validate command (basic security check)
    if not command or len(command) > 500:
        await message.answer(
            "Команда должна быть от 1 до 500 символов.",
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    server_name = data.get("console_server")
    hash8 = data.get("console_hash", "")
    domain = data.get("domain")

    if not server_name:
        await message.answer("Сессия консоли потеряна. Начните заново через меню сервера.")
        await state.set_state(None)
        return

    # Allow-list check for remote commands
    if not _is_remote_command_allowed(command):
        await message.answer(
            "Команда запрещена политикой безопасности.\n"
            "Разрешите её в BOT_ALLOWED_REMOTE_COMMANDS.",
            parse_mode="HTML",
        )
        return

    # Store pending command and ask for confirmation
    await state.update_data(console_pending_command=command)
    await state.set_state(RemoteConsoleFSM.confirm_command)

    await message.answer(
        f"<b>Подтвердите выполнение</b>\n"
        f"Сервер: <code>{_esc(server_name)}</code>\n"
        f"{_domain_line(domain)}\n\n"
        f"<code>PS&gt; {_esc(command)}</code>",
        parse_mode="HTML",
        reply_markup=_build_console_confirm_kb(hash8),
    )


@router.message(RemoteConsoleFSM.confirm_command)
async def fsm_console_confirm_guard(message: Message) -> None:
    """Guard: require confirmation before execution."""
    await message.answer("Подтвердите выполнение через кнопки ниже или отмените.")


@router.callback_query(F.data.regexp(r"^concancel:[a-f0-9]{8}$"))
async def callback_console_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Cancel pending console command."""
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer("Доступ запрещён.", show_alert=True)
        return

    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    server_name = data.get("console_server") or _resolve_server(data, hash8)

    await state.update_data(console_pending_command=None)
    await state.set_state(RemoteConsoleFSM.waiting_command)
    if domain:
        await state.update_data(domain=domain)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Команда отменена.\n\n<b>Консоль: {_esc(server_name or '?')}</b>\n{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=_build_console_kb(hash8),
    )


@router.callback_query(F.data.regexp(r"^conrun:[a-f0-9]{8}$"))
async def callback_console_run(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute confirmed console command."""
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer("Доступ запрещён.", show_alert=True)
        return

    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    command = data.get("console_pending_command")
    server_name = data.get("console_server") or _resolve_server(data, hash8)
    domain = data.get("domain")

    if not command or not server_name:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            "Команда не найдена. Начните заново через консоль сервера.",
            reply_markup=_build_console_kb(hash8),
        )
        await state.set_state(RemoteConsoleFSM.waiting_command)
        return

    if not _is_remote_command_allowed(command):
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            "Команда запрещена политикой безопасности.\n"
            "Разрешите её в BOT_ALLOWED_REMOTE_COMMANDS.",
            reply_markup=_build_console_kb(hash8),
        )
        await state.set_state(RemoteConsoleFSM.waiting_command)
        return

    await state.update_data(console_pending_command=None)
    await state.set_state(RemoteConsoleFSM.waiting_command)
    if domain:
        await state.update_data(domain=domain)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"<b>Консоль: {_esc(server_name)}</b>\n"
        f"{_domain_line(domain)}\n\n"
        f"<code>PS&gt; {_esc(command)}</code>\n\n"
        "Выполнение...",
        parse_mode="HTML",
    )

    result = await ad.run_remote_command(server_name, command, server=domain)

    if result.success:
        output = (result.data or {}).get("Output", "") or "(нет вывода)"
        text = (
            f"<b>Консоль: {_esc(server_name)}</b>\n"
            f"{_domain_line(domain)}\n\n"
            f"<code>PS&gt; {_esc(command)}</code>\n\n"
            f"<pre>{_esc(output)}</pre>\n\n"
            "<i>Введите следующую команду или /exit для выхода</i>"
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Удалённая команда",
            f"Сервер: {server_name} | Команда: {command[:50]}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_remote_command",
            f"server={server_name} cmd={command[:50]}",
            True,
            None,
            None,
        )
    else:
        text = (
            f"<b>Консоль: {_esc(server_name)}</b>\n"
            f"{_domain_line(domain)}\n\n"
            f"<code>PS&gt; {_esc(command)}</code>\n\n"
            f"<b>Ошибка:</b> {_esc(result.error or 'Неизвестная ошибка')}\n\n"
            "<i>Введите следующую команду или /exit для выхода</i>"
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "server_remote_command",
            f"server={server_name} cmd={command[:50]}",
            False,
            result.error,
            None,
        )

    if len(text) > 4000:
        text = text[:4000] + "\n..."

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=_build_console_kb(hash8),
    )


@router.callback_query(F.data.regexp(r"^conexit:[a-f0-9]{8}$"))
async def callback_console_exit(callback: CallbackQuery, state: FSMContext) -> None:
    """Exit console mode."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    server_name = data.get("console_server") or _resolve_server(data, hash8)
    domain = data.get("domain")

    await state.set_state(None)
    await state.update_data(domain=domain)

    if server_name:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"Консоль <b>{_esc(server_name)}</b> закрыта.\n"
            f"{_domain_line(domain)}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="← К серверу", callback_data=f"srv:{hash8}")],
                [InlineKeyboardButton(text="← К списку серверов", callback_data="srvp:0")],
            ]),
        )
    else:
        await safe_edit_text(callback.message, "Консоль закрыта.")  # type: ignore[union-attr]
