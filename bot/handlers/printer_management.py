"""
Printer management: list print servers, printers, queues, and actions.
"""

from __future__ import annotations

import hashlib
from math import ceil

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import settings, DOMAINS
from bot.services.ad_service import ADService
from bot.services.audit_log import log_user_action
from bot.services.audit_notifier import notify_admin_action
from bot.utils.helpers import _esc, format_operation_error, format_operation_success, require_domain
from bot.utils.telegram import safe_edit_text

router = Router(name="printer_management")

ad = ADService()

PRINTERS_PER_PAGE = 8
JOBS_PER_PAGE = 10
SERVERS_PER_PAGE = 10


class PrinterFSM(StatesGroup):
    waiting_search = State()


# ── Helpers ─────────────────────────────────────────────────────


def _h(name: str) -> str:
    return hashlib.md5(name.encode()).hexdigest()[:8]


def _domain_line(domain: str | None) -> str:
    if not domain:
        return "Домен: <i>не выбран</i>"
    if domain == "all":
        return "Домен: <b>Все домены</b>"
    if domain in DOMAINS:
        label = DOMAINS[domain]["label"]
        return f"Домен: <b>{label}</b> (<code>{_esc(domain)}</code>)"
    return f"Домен: <b>{_esc(domain)}</b>"


def _section_header(title: str, domain: str | None) -> str:
    return f"<b>{_esc(title)}</b>\n{_domain_line(domain)}"


def _status_icon(jobs: int, offline: bool) -> str:
    if offline:
        return "OFF"
    if jobs and jobs > 0:
        return "Q"
    return "OK"


def _resolve_printer(state_data: dict, hash8: str) -> str | None:
    cache: dict[str, str] = state_data.get("printers_cache", {})
    return cache.get(hash8)


def _resolve_server(state_data: dict, hash8: str) -> str | None:
    cache: dict[str, str] = state_data.get("print_servers_cache", {})
    return cache.get(hash8)


async def _get_print_servers_with_domain(domain: str) -> tuple[list[str], dict[str, str]]:
    if settings.print.servers_list:
        servers = settings.print.servers_list
        if domain != "all":
            return servers, {s: domain for s in servers}
        return servers, {s: "" for s in servers}

    domains = [domain] if domain != "all" else list(DOMAINS.keys())
    result: list[str] = []
    mapping: dict[str, str] = {}
    seen: set[str] = set()

    for d in domains:
        data, error = await ad.get_servers(server=d)
        if error or data is None:
            continue

        servers = data.get("Servers", [])
        for s in servers:
            name_raw = s.get("Name") or ""
            name = name_raw.lower()
            desc = (s.get("Description") or "").lower()
            if any(k in name for k in ("print", "prt", "prn", "spool")) or any(
                k in desc for k in ("print", "printer", "принтер", "печать")
            ):
                if name_raw and name_raw not in seen:
                    seen.add(name_raw)
                    result.append(name_raw)
                    mapping[name_raw] = d

    return result, mapping


def _menu_text(domain: str | None) -> str:
    return _section_header("Сисадминство — Принтеры", domain)


def _menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Серверы печати", callback_data="prn:servers")],
        [InlineKeyboardButton(text="Поиск принтера", callback_data="prn:search")],
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ])


def _servers_text(servers: list[str], page: int, domain: str) -> str:
    total = len(servers)
    total_pages = max(1, ceil(total / SERVERS_PER_PAGE))
    start = page * SERVERS_PER_PAGE
    end = start + SERVERS_PER_PAGE
    page_items = servers[start:end]

    lines = [
        _section_header(f"Серверы печати ({total}, стр. {page + 1}/{total_pages})", domain),
        "",
    ]
    for i, s in enumerate(page_items, start=start + 1):
        lines.append(f"  {i}. <code>{_esc(s)}</code>")
    if not page_items:
        lines.append("  (серверы не найдены)")
    return "\n".join(lines)


def _servers_kb(servers: list[str], page: int) -> InlineKeyboardMarkup:
    total = len(servers)
    total_pages = max(1, ceil(total / SERVERS_PER_PAGE))
    start = page * SERVERS_PER_PAGE
    end = start + SERVERS_PER_PAGE
    page_items = servers[start:end]

    rows: list[list[InlineKeyboardButton]] = []
    for s in page_items:
        rows.append([InlineKeyboardButton(text=s, callback_data=f"prns:{_h(s)}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"prnsp:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"prnsp:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Назад", callback_data="menu:printers")])
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _printers_text(printers: list[dict], page: int, server: str, domain: str) -> str:
    total = len(printers)
    total_pages = max(1, ceil(total / PRINTERS_PER_PAGE))
    start = page * PRINTERS_PER_PAGE
    end = start + PRINTERS_PER_PAGE
    page_items = printers[start:end]

    lines = [
        _section_header(
            f"Принтеры: {server} ({total}, стр. {page + 1}/{total_pages})",
            domain,
        ),
        "",
    ]
    for i, p in enumerate(page_items, start=start + 1):
        name = p.get("Name", "?")
        jobs = int(p.get("Jobs", 0) or 0)
        offline = bool(p.get("WorkOffline", False))
        icon = _status_icon(jobs, offline)
        lines.append(f"  {i}. [{icon}] <code>{_esc(name)}</code> (jobs: {jobs})")
    if not page_items:
        lines.append("  (принтеры не найдены)")
    return "\n".join(lines)


def _printers_kb(printers: list[dict], page: int) -> InlineKeyboardMarkup:
    total = len(printers)
    total_pages = max(1, ceil(total / PRINTERS_PER_PAGE))
    start = page * PRINTERS_PER_PAGE
    end = start + PRINTERS_PER_PAGE
    page_items = printers[start:end]

    rows: list[list[InlineKeyboardButton]] = []
    for p in page_items:
        name = p.get("Name", "?")
        rows.append([InlineKeyboardButton(text=name, callback_data=f"prn:{_h(name)}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"prnp:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"prnp:{page + 1}"))
        rows.append(nav)

    rows.append([
        InlineKeyboardButton(text="Очистить все очереди", callback_data="prnclr_srv"),
        InlineKeyboardButton(text="Spooler", callback_data="prnsp"),
    ])
    rows.append([
        InlineKeyboardButton(text="Диагностика", callback_data="prndiag"),
    ])
    rows.append([InlineKeyboardButton(text="← К серверам", callback_data="prn:servers")])
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _printer_detail_text(p: dict, server: str, domain: str) -> str:
    name = p.get("Name", "?")
    share = p.get("ShareName", "")
    driver = p.get("DriverName", "")
    port = p.get("PortName", "")
    loc = p.get("Location", "")
    comment = p.get("Comment", "")
    jobs = p.get("Jobs", 0)
    status = p.get("PrinterStatus", "")
    offline = p.get("WorkOffline", False)

    lines = [
        _section_header(f"Принтер: {name}", domain),
        f"Сервер: <code>{_esc(server)}</code>",
        f"Статус: {_esc(str(status))} | Offline: {_esc(str(offline))}",
        f"Jobs: {jobs}",
    ]
    if share:
        lines.append(f"Share: {_esc(share)}")
    if driver:
        lines.append(f"Driver: {_esc(driver)}")
    if port:
        lines.append(f"Port: {_esc(port)}")
    if loc:
        lines.append(f"Location: {_esc(loc)}")
    if comment:
        lines.append(f"Comment: {_esc(comment)}")
    return "\n".join(lines)


def _printer_detail_kb(printer_name: str) -> InlineKeyboardMarkup:
    h = _h(printer_name)
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Очередь", callback_data=f"prnq:{h}:0")],
        [
            InlineKeyboardButton(text="Пауза", callback_data=f"prnpause:{h}"),
            InlineKeyboardButton(text="Возобновить", callback_data=f"prnresume:{h}"),
        ],
        [InlineKeyboardButton(text="Очистить очередь", callback_data=f"prnclr:{h}")],
        [InlineKeyboardButton(text="← К списку", callback_data="prnp:0")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ])


def _jobs_text(jobs: list[dict], page: int, printer: str, server: str, domain: str) -> str:
    total = len(jobs)
    total_pages = max(1, ceil(total / JOBS_PER_PAGE))
    start = page * JOBS_PER_PAGE
    end = start + JOBS_PER_PAGE
    page_items = jobs[start:end]

    lines = [
        _section_header(
            f"Очередь: {printer} ({total}, стр. {page + 1}/{total_pages})",
            domain,
        ),
        f"Сервер: <code>{_esc(server)}</code>",
        "",
    ]
    if not page_items:
        lines.append("  (очередь пуста)")
    else:
        for j in page_items:
            jid = j.get("Id", "?")
            user = j.get("UserName", "?")
            doc = j.get("DocumentName", "")
            status = j.get("JobStatus", "")
            pages = j.get("PagesPrinted", "?")
            totalp = j.get("TotalPages", "?")
            lines.append(f"  #{jid} <code>{_esc(user)}</code> | {pages}/{totalp} | {_esc(str(status))}")
            if doc:
                lines.append(f"      {_esc(doc[:120])}")
    return "\n".join(lines)


def _jobs_kb(printer_name: str, jobs: list[dict], page: int) -> InlineKeyboardMarkup:
    h = _h(printer_name)
    total = len(jobs)
    total_pages = max(1, ceil(total / JOBS_PER_PAGE))

    rows: list[list[InlineKeyboardButton]] = []
    start = page * JOBS_PER_PAGE
    end = start + JOBS_PER_PAGE
    page_items = jobs[start:end]

    for j in page_items:
        jid = j.get("Id")
        if jid is None:
            continue
        rows.append([InlineKeyboardButton(text=f"Удалить #{jid}", callback_data=f"prnjob:{h}:{jid}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"prnq:{h}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"prnq:{h}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="Очистить очередь", callback_data=f"prnclr:{h}")])
    rows.append([InlineKeyboardButton(text="← К принтеру", callback_data=f"prn:{h}")])
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _diagnostics_text(server: str, domain: str | None, printers: list[dict], spooler: dict | None) -> str:
    total = len(printers)
    offline = [p for p in printers if p.get("WorkOffline")]
    queued = sorted(printers, key=lambda p: int(p.get("Jobs", 0) or 0), reverse=True)
    top = [p for p in queued if int(p.get("Jobs", 0) or 0) > 0][:5]

    lines = [
        _section_header(f"Диагностика сервера: {server}", domain),
        "",
    ]

    if spooler:
        status = spooler.get("Status", "?")
        lines.append(f"Spooler: <b>{_esc(str(status))}</b>")
    else:
        lines.append("Spooler: <i>нет данных</i>")

    lines.append(f"Всего принтеров: <b>{total}</b>")
    lines.append(f"Offline: <b>{len(offline)}</b>")

    if offline:
        lines.append("")
        lines.append("Offline принтеры:")
        for p in offline[:10]:
            lines.append(f"  - <code>{_esc(p.get('Name','?'))}</code>")
        if len(offline) > 10:
            lines.append(f"  ... и ещё {len(offline) - 10}")

    if top:
        lines.append("")
        lines.append("Топ очередей:")
        for p in top:
            lines.append(f"  - <code>{_esc(p.get('Name','?'))}</code> (jobs: {int(p.get('Jobs',0) or 0)})")

    if not offline and not top:
        lines.append("")
        lines.append("Очереди спокойные, проблем не видно.")

    return "\n".join(lines)


# ── Entry points ───────────────────────────────────────────────


@router.message(Command("printers", "printer"))
async def cmd_printers(message: Message, state: FSMContext) -> None:
    domain = await require_domain(message, state, allow_all=True)
    if not domain:
        return
    await message.answer(_menu_text(domain), parse_mode="HTML", reply_markup=_menu_kb())


@router.callback_query(F.data == "menu:printers")
async def callback_menu_printers(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await callback.answer("Выберите домен: /domain", show_alert=True)
        return
    await safe_edit_text(callback.message, _menu_text(domain), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "prn:servers")
async def callback_prn_servers(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await callback.answer("Выберите домен: /domain", show_alert=True)
        return

    servers, mapping = await _get_print_servers_with_domain(domain)
    if not servers:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            "Сервера печати не найдены. Укажите PRINT_SERVERS в .env или настройте AD фильтр.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="← Назад", callback_data="menu:printers")],
            ]),
        )
        return

    cache = {_h(s): s for s in servers}
    await state.update_data(
        print_servers_cache=cache,
        print_servers_list=servers,
        print_servers_map=mapping,
    )

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _servers_text(servers, page=0, domain=domain),
        parse_mode="HTML",
        reply_markup=_servers_kb(servers, page=0),
    )


@router.callback_query(F.data.regexp(r"^prnsp:(\d+)$"))
async def callback_prn_servers_page(callback: CallbackQuery, state: FSMContext) -> None:
    page = int((callback.data or "").split(":")[1])
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain") or ""
    servers = data.get("print_servers_list", [])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _servers_text(servers, page=page, domain=domain),
        parse_mode="HTML",
        reply_markup=_servers_kb(servers, page=page),
    )


# ── Print server → printers ────────────────────────────────────


@router.callback_query(F.data.regexp(r"^prns:[a-f0-9]{8}$"))
async def callback_select_print_server(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    hash8 = (callback.data or "").split(":")[1]
    server_name = _resolve_server(data, hash8)
    if not server_name:
        await callback.answer("Сервер не найден.", show_alert=True)
        return

    printers_data, error = await ad.get_printers(server_name)
    if error or printers_data is None:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("принтеры", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    printers = printers_data.get("Printers", [])
    cache = {_h(p.get("Name", "")): p.get("Name", "") for p in printers if p.get("Name")}
    server_domain = (data.get("print_servers_map") or {}).get(server_name) or domain
    await state.update_data(
        selected_print_server=server_name,
        selected_print_server_domain=server_domain,
        printers_cache=cache,
        printers_data=printers,
    )

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _printers_text(printers, page=0, server=server_name, domain=domain),
        parse_mode="HTML",
        reply_markup=_printers_kb(printers, page=0),
    )


@router.callback_query(F.data.regexp(r"^prnp:(\d+)$"))
async def callback_printers_page(callback: CallbackQuery, state: FSMContext) -> None:
    page = int((callback.data or "").split(":")[1])
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printers = data.get("printers_data", [])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _printers_text(printers, page=page, server=server, domain=domain),
        parse_mode="HTML",
        reply_markup=_printers_kb(printers, page=page),
    )


@router.callback_query(F.data.regexp(r"^prn:[a-f0-9]{8}$"))
async def callback_printer_detail(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    hash8 = (callback.data or "").split(":")[1]
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    printers = data.get("printers_data", [])
    printer = next((p for p in printers if p.get("Name") == printer_name), {})

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _printer_detail_text(printer, server, domain),
        parse_mode="HTML",
        reply_markup=_printer_detail_kb(printer_name),
    )


# ── Queue & actions ────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^prnq:[a-f0-9]{8}:\d+$"))
async def callback_printer_queue(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    page = int(parts[2])
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    jobs_data, error = await ad.get_printer_jobs(server, printer_name)
    if error or jobs_data is None:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("очередь", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    jobs = jobs_data.get("Jobs", [])
    await state.update_data(printer_jobs=jobs)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _jobs_text(jobs, page, printer_name, server, domain),
        parse_mode="HTML",
        reply_markup=_jobs_kb(printer_name, jobs, page),
    )


@router.callback_query(F.data.regexp(r"^prnclr:[a-f0-9]{8}$"))
async def callback_printer_clear_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Да, очистить", callback_data=f"prnclr_ok:{hash8}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"prn:{hash8}"),
        ]
    ])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Очистить очередь принтера <b>{_esc(printer_name)}</b>?\n{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^prnclr_ok:[a-f0-9]{8}$"))
async def callback_printer_clear_execute(callback: CallbackQuery, state: FSMContext) -> None:
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    result = await ad.clear_printer_jobs(server, printer_name)
    if result.success:
        text = format_operation_success(f"Очередь очищена: <b>{_esc(printer_name)}</b>")
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Очистка очереди принтера",
            f"Сервер: {server} | Принтер: {printer_name}",
        )
        await log_user_action(
            callback.from_user.id, callback.from_user.full_name,
            "printer_clear_queue",
            f"server={server} printer={printer_name}",
            True, None, None,
        )
    else:
        text = format_operation_error("очистка очереди", result.error or "Неизвестная ошибка")

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{_domain_line(domain)}\n{text}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К принтеру", callback_data=f"prn:{hash8}")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^prnpause:[a-f0-9]{8}$"))
async def callback_printer_pause(callback: CallbackQuery, state: FSMContext) -> None:
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    result = await ad.pause_printer(server, printer_name)
    if result.success:
        text = format_operation_success(f"Принтер на паузе: <b>{_esc(printer_name)}</b>")
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Пауза принтера",
            f"Сервер: {server} | Принтер: {printer_name}",
        )
        await log_user_action(
            callback.from_user.id, callback.from_user.full_name,
            "printer_pause",
            f"server={server} printer={printer_name}",
            True, None, None,
        )
    else:
        text = format_operation_error("пауза", result.error or "Неизвестная ошибка")

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{_domain_line(domain)}\n{text}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К принтеру", callback_data=f"prn:{hash8}")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^prnresume:[a-f0-9]{8}$"))
async def callback_printer_resume(callback: CallbackQuery, state: FSMContext) -> None:
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    result = await ad.resume_printer(server, printer_name)
    if result.success:
        text = format_operation_success(f"Принтер активен: <b>{_esc(printer_name)}</b>")
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Возобновление принтера",
            f"Сервер: {server} | Принтер: {printer_name}",
        )
        await log_user_action(
            callback.from_user.id, callback.from_user.full_name,
            "printer_resume",
            f"server={server} printer={printer_name}",
            True, None, None,
        )
    else:
        text = format_operation_error("возобновление", result.error or "Неизвестная ошибка")

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{_domain_line(domain)}\n{text}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К принтеру", callback_data=f"prn:{hash8}")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^prnjob:[a-f0-9]{8}:\d+$"))
async def callback_printer_job_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    job_id = parts[2]
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"Да, удалить #{job_id}", callback_data=f"prnjob_ok:{hash8}:{job_id}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"prnq:{hash8}:0"),
        ]
    ])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Удалить задание <b>#{job_id}</b> на принтере <b>{_esc(printer_name)}</b>?\n{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^prnjob_ok:[a-f0-9]{8}:\d+$"))
async def callback_printer_job_execute(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    job_id = int(parts[2])
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printer_name = _resolve_printer(data, hash8)
    if not printer_name:
        await callback.answer("Принтер не найден.", show_alert=True)
        return

    result = await ad.remove_print_job(server, job_id)
    if result.success:
        text = format_operation_success(f"Задание #{job_id} удалено")
        await log_user_action(
            callback.from_user.id, callback.from_user.full_name,
            "printer_remove_job",
            f"server={server} printer={printer_name} job={job_id}",
            True, None, None,
        )
    else:
        text = format_operation_error("удаление задания", result.error or "Неизвестная ошибка")

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{_domain_line(domain)}\n{text}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К очереди", callback_data=f"prnq:{hash8}:0")],
        ]),
    )


@router.callback_query(F.data == "prnsp")
async def callback_prn_spooler_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    if not server:
        await callback.answer("Сервер не выбран.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Да, перезапустить", callback_data="prnsp_ok"),
            InlineKeyboardButton(text="Отмена", callback_data="prnp:0"),
        ]
    ])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Перезапустить службу печати на <b>{_esc(server)}</b>?\n{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "prnsp_ok")
async def callback_prn_spooler_execute(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    server_domain = data.get("selected_print_server_domain") or (domain if domain != "all" else "")
    if not server:
        await callback.answer("Сервер не выбран.", show_alert=True)
        return

    result = await ad.restart_spooler(server, server=server_domain or None)
    if result.success:
        text = format_operation_success(f"Spooler перезапущен на <b>{_esc(server)}</b>")
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Перезапуск Spooler",
            f"Сервер: {server}",
        )
        await log_user_action(
            callback.from_user.id, callback.from_user.full_name,
            "printer_spooler_restart",
            f"server={server}",
            True, None, None,
        )
    else:
        text = format_operation_error("spooler", result.error or "Неизвестная ошибка")

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{_domain_line(domain)}\n{text}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К принтерам", callback_data="prnp:0")],
        ]),
    )


@router.callback_query(F.data == "prnclr_srv")
async def callback_clear_server_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    if not server:
        await callback.answer("Сервер не выбран.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Да, очистить все", callback_data="prnclr_srv_ok"),
            InlineKeyboardButton(text="Отмена", callback_data="prnp:0"),
        ]
    ])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Очистить все очереди на сервере <b>{_esc(server)}</b>?\n{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "prnclr_srv_ok")
async def callback_clear_server_execute(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    printers = data.get("printers_data", [])

    if not server:
        await callback.answer("Сервер не выбран.", show_alert=True)
        return

    cleared = 0
    failed = 0
    for p in printers:
        name = p.get("Name")
        if not name:
            continue
        res = await ad.clear_printer_jobs(server, name)
        if res.success:
            cleared += 1
        else:
            failed += 1

    text = format_operation_success(
        f"Очистка очередей завершена. Успешно: {cleared}, Ошибок: {failed}"
    )
    await notify_admin_action(
        callback.bot, callback.from_user,
        "Очистка всех очередей",
        f"Сервер: {server}",
    )
    await log_user_action(
        callback.from_user.id, callback.from_user.full_name,
        "printer_clear_server",
        f"server={server} ok={cleared} fail={failed}",
        True, None, None,
    )

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{_domain_line(domain)}\n{text}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К принтерам", callback_data="prnp:0")],
        ]),
    )


@router.callback_query(F.data == "prndiag")
async def callback_prn_diagnostics(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    server = data.get("selected_print_server", "")
    server_domain = data.get("selected_print_server_domain") or (domain if domain != "all" else "")

    if not server:
        await callback.answer("Сервер не выбран.", show_alert=True)
        return

    printers = data.get("printers_data", [])
    if not printers:
        printers_data, error = await ad.get_printers(server)
        if error or printers_data is None:
            await safe_edit_text(callback.message,  # type: ignore[union-attr]
                format_operation_error("принтеры", error or "Неизвестная ошибка"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="← К принтерам", callback_data="prnp:0")],
                ]),
            )
            return
        printers = printers_data.get("Printers", [])
        await state.update_data(printers_data=printers)

    spooler_data, spooler_error = await ad.get_spooler_status(server, server=server_domain or None)
    spooler = spooler_data if not spooler_error else None

    text = _diagnostics_text(server, server_domain or domain, printers, spooler)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К принтерам", callback_data="prnp:0")],
            [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
        ]),
    )


# ── Search ─────────────────────────────────────────────────────


@router.callback_query(F.data == "prn:search")
async def callback_prn_search(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(PrinterFSM.waiting_search)
    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        "Введите часть имени принтера:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Назад", callback_data="menu:printers")],
        ]),
    )


@router.message(PrinterFSM.waiting_search)
async def fsm_prn_search(message: Message, state: FSMContext) -> None:
    query = (message.text or "").strip()
    if len(query) < 2:
        await message.answer("Введите минимум 2 символа.")
        return

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await message.answer("Выберите домен: /domain")
        await state.set_state(None)
        return

    servers, _ = await _get_print_servers_with_domain(domain)
    if not servers:
        await message.answer("Сервера печати не найдены.")
        await state.set_state(None)
        return

    matches: list[dict] = []
    for srv in servers:
        printers_data, error = await ad.get_printers(srv)
        if error or printers_data is None:
            continue
        for p in printers_data.get("Printers", []):
            name = (p.get("Name") or "")
            if query.lower() in name.lower():
                p["_server"] = srv
                matches.append(p)

    if not matches:
        await message.answer("Ничего не найдено.")
        await state.set_state(None)
        return

    lines = [_section_header(f"Найдено принтеров: {len(matches)}", domain), ""]
    for p in matches[:30]:
        lines.append(f"- <code>{_esc(p.get('Name','?'))}</code> @ <code>{_esc(p.get('_server','?'))}</code>")
    if len(matches) > 30:
        lines.append(f"... и ещё {len(matches) - 30}")

    await message.answer("\n".join(lines), parse_mode="HTML")
    await state.set_state(None)
