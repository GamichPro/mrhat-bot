"""
VMware vSphere management: /vms — datacenter navigation, VM power control.

Navigation: /vms -> Datacenters -> Hosts -> VMs -> Power actions.
"""

from __future__ import annotations

import hashlib
from math import ceil

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import DOMAINS
from bot.services.ad_service import ADService
from bot.services.audit_log import log_user_action
from bot.services.audit_notifier import notify_admin_action
from bot.utils.helpers import _esc, format_operation_error, format_operation_success
from bot.utils.telegram import safe_edit_text

router = Router(name="vmware_management")

ad = ADService()

VMS_PER_PAGE = 8
HOSTS_PER_PAGE = 10


# ── Helpers ─────────────────────────────────────────────────────


def _h(name: str) -> str:
    """8-char hex hash for compact callback_data."""
    return hashlib.md5(name.encode()).hexdigest()[:8]


def _resolve(state_data: dict, cache_key: str, hash8: str) -> str | None:
    cache: dict[str, str] = state_data.get(cache_key, {})
    return cache.get(hash8)


def _power_icon(state: str) -> str:
    if state == "PoweredOn":
        return "ON"
    if state == "PoweredOff":
        return "OFF"
    return "..."


def _domain_line(domain: str | None) -> str:
    if not domain:
        return "Домен: <i>не выбран</i>"
    if domain in DOMAINS:
        label = DOMAINS[domain]["label"]
        return f"Домен: <b>{label}</b> (<code>{domain}</code>)"
    return f"Домен: <b>{_esc(domain)}</b>"


def _section_header(title: str, domain: str | None) -> str:
    return f"<b>{_esc(title)}</b>\n{_domain_line(domain)}"


# ── /vms command — entry point ──────────────────────────────────


@router.message(Command("vms"))
async def cmd_vms(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Entry point: show datacenters or search VMs."""
    query = (command.args or "").strip()
    state_data = await state.get_data()
    domain = state_data.get("domain")

    if query:
        # Direct search mode
        wait_msg = await message.answer(f"Поиск VM: {_esc(query)}...", parse_mode="HTML")
        data, error = await ad.get_vms(query=query)
        if error or data is None:
            await safe_edit_text(wait_msg, 
                format_operation_error("поиск VM", error or "Неизвестная ошибка"),
                parse_mode="HTML",
            )
            return
        vms = data.get("VMs", [])
        if not vms:
            await safe_edit_text(wait_msg, 
                f"VM по запросу '{_esc(query)}' не найдены.", parse_mode="HTML",
            )
            return
        # Cache VMs
        cache = {_h(v["Name"]): v["Name"] for v in vms}
        await state.update_data(vms_cache=cache, vms_data=vms, vms_query=query)
        await safe_edit_text(wait_msg, 
            _build_vms_text(vms, 0, query, domain),
            parse_mode="HTML",
            reply_markup=_build_vms_kb(vms, 0, query),
        )
        return

    # No query — show datacenter navigation
    wait_msg = await message.answer("Подключение к vCenter...")
    dcs, error = await ad.get_datacenters()
    if error or dcs is None:
        await safe_edit_text(wait_msg, 
            format_operation_error("vCenter", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    if not dcs:
        await safe_edit_text(wait_msg, "Датацентры не найдены.", parse_mode="HTML")
        return

    # If single DC — go straight to hosts
    if len(dcs) == 1:
        dc_name = dcs[0]["Name"]
        await state.update_data(vc_dc=dc_name)
        await _show_dc_hosts(wait_msg, state, dc_name, edit=True)
        return

    # Multiple DCs — show selection
    cache = {_h(dc["Name"]): dc["Name"] for dc in dcs}
    await state.update_data(dc_cache=cache)

    rows: list[list[InlineKeyboardButton]] = []
    for dc in dcs:
        rows.append([
            InlineKeyboardButton(text=dc["Name"], callback_data=f"vcdc:{_h(dc['Name'])}"),
        ])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    await safe_edit_text(wait_msg, 
        _section_header(f"vCenter: Датацентры ({len(dcs)})", domain),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


# ── Datacenter selection ────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^vcdc:[a-f0-9]{8}$"))
async def callback_select_dc(callback: CallbackQuery, state: FSMContext) -> None:
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()
    data = await state.get_data()
    dc_name = _resolve(data, "dc_cache", hash8)
    if not dc_name:
        await callback.answer("DC не найден.", show_alert=True)
        return
    await state.update_data(vc_dc=dc_name)
    await _show_dc_hosts(callback.message, state, dc_name, edit=True)  # type: ignore[arg-type]


@router.callback_query(F.data == "vcdc:back")
async def callback_back_to_dcs(callback: CallbackQuery, state: FSMContext) -> None:
    """Go back to datacenter list."""
    await callback.answer()
    dcs, error = await ad.get_datacenters()
    if error or not dcs:
        await callback.answer("Ошибка загрузки.", show_alert=True)
        return

    cache = {_h(dc["Name"]): dc["Name"] for dc in dcs}
    await state.update_data(dc_cache=cache)

    rows: list[list[InlineKeyboardButton]] = []
    for dc in dcs:
        rows.append([
            InlineKeyboardButton(text=dc["Name"], callback_data=f"vcdc:{_h(dc['Name'])}"),
        ])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _section_header(f"vCenter: Датацентры ({len(dcs)})", domain),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


# ── Host list in datacenter ─────────────────────────────────────


async def _show_dc_hosts(msg: Message, state: FSMContext, dc_name: str, edit: bool = False) -> None:
    """Show ESXi hosts in a datacenter."""
    state_data = await state.get_data()
    domain = state_data.get("domain")
    hosts, error = await ad.get_dc_hosts(dc_name)
    if error or hosts is None:
        text = format_operation_error("хосты", error or "Неизвестная ошибка")
        if edit:
            await msg.edit_text(text, parse_mode="HTML")
        else:
            await msg.answer(text, parse_mode="HTML")
        return

    if not hosts:
        text = (
            f"<b>{_esc(dc_name)}</b>: хосты не найдены.\n"
            f"{_domain_line(domain)}"
        )
        if edit:
            await msg.edit_text(text, parse_mode="HTML")
        else:
            await msg.answer(text, parse_mode="HTML")
        return

    cache = {_h(h["Name"]): h["Name"] for h in hosts}
    await state.update_data(host_cache=cache, hosts_data=hosts)

    lines = [
        _section_header(f"DC: {dc_name} — Хосты ({len(hosts)})", domain),
        "",
    ]
    for i, h in enumerate(hosts, 1):
        conn = "OK" if h["ConnectionState"] == "connected" else h["ConnectionState"]
        cluster = f" [{_esc(h['Cluster'])}]" if h.get("Cluster") else ""
        lines.append(f"  {i}. <code>{_esc(h['Name'])}</code> ({conn}){cluster}")

    rows: list[list[InlineKeyboardButton]] = []
    for h in hosts:
        name = h["Name"]
        short = name.split(".")[0] if "." in name else name
        rows.append([
            InlineKeyboardButton(text=short, callback_data=f"vch:{_h(name)}:0"),
        ])
    rows.append([InlineKeyboardButton(text="← Датацентры", callback_data="vcdc:back")])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    text = "\n".join(lines)
    if edit:
        await msg.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    else:
        await msg.answer(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.regexp(r"^vch_back$"))
async def callback_back_to_hosts(callback: CallbackQuery, state: FSMContext) -> None:
    """Go back to host list."""
    await callback.answer()
    data = await state.get_data()
    dc_name = data.get("vc_dc", "")
    domain = data.get("domain")
    if not dc_name:
        await callback.answer("DC не найден.", show_alert=True)
        return
    await _show_dc_hosts(callback.message, state, dc_name, edit=True)  # type: ignore[arg-type]


# ── VM list on a host ────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^vch:[a-f0-9]{8}:\d+$"))
async def callback_host_vms(callback: CallbackQuery, state: FSMContext) -> None:
    """Show VMs on a specific ESXi host with pagination."""
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    page = int(parts[2])
    await callback.answer()

    data = await state.get_data()
    host_name = _resolve(data, "host_cache", hash8)
    if not host_name:
        await callback.answer("Хост не найден.", show_alert=True)
        return

    # Load VMs for this host
    vms, error = await ad.get_host_vms(host_name)
    if error or vms is None:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("VM на хосте", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    # Cache
    cache = {_h(v["Name"]): v["Name"] for v in vms}
    await state.update_data(vms_cache=cache, vms_data=vms, vms_host=host_name, vms_host_hash=hash8)

    short_host = host_name.split(".")[0] if "." in host_name else host_name
    domain = data.get("domain")
    text = _build_host_vms_text(vms, page, short_host, domain)
    kb = _build_host_vms_kb(vms, page, hash8)

    await safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=kb)  # type: ignore[union-attr]


def _build_host_vms_text(vms: list, page: int, host_label: str, domain: str | None) -> str:
    total = len(vms)
    total_pages = max(1, ceil(total / VMS_PER_PAGE))
    start = page * VMS_PER_PAGE
    end = start + VMS_PER_PAGE
    page_vms = vms[start:end]

    lines = [
        _section_header(
            f"Хост: {host_label} — VM ({total}, стр. {page + 1}/{total_pages})",
            domain,
        ),
        "",
    ]

    for i, vm in enumerate(page_vms, start=start + 1):
        name = vm.get("Name", "?")
        power = vm.get("PowerState", "?")
        cpu = vm.get("NumCPU", "?")
        ram = vm.get("MemoryGB", "?")
        icon = _power_icon(power)
        lines.append(
            f"  {i}. [{icon}] <code>{_esc(name)}</code>\n"
            f"      CPU: {cpu} | RAM: {ram}GB"
        )

    if not page_vms:
        lines.append("  (нет VM на этом хосте)")

    return "\n".join(lines)


def _build_host_vms_kb(vms: list, page: int, host_hash: str) -> InlineKeyboardMarkup:
    total = len(vms)
    total_pages = max(1, ceil(total / VMS_PER_PAGE))
    start = page * VMS_PER_PAGE
    end = start + VMS_PER_PAGE
    page_vms = vms[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    # VM buttons (2 per row)
    row: list[InlineKeyboardButton] = []
    for vm in page_vms:
        name = vm.get("Name", "?")
        h = _h(name)
        power = vm.get("PowerState", "?")
        icon = _power_icon(power)
        btn_text = f"[{icon}] {name}"
        if len(btn_text) > 30:
            btn_text = btn_text[:27] + "..."
        row.append(InlineKeyboardButton(text=btn_text, callback_data=f"vm:{h}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    # Pagination
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"vch:{host_hash}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"vch:{host_hash}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Хосты", callback_data="vch_back")])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    return InlineKeyboardMarkup(inline_keyboard=rows)


# ── Search results (flat VM list) ────────────────────────────────


def _build_vms_text(vms: list, page: int, query: str = "", domain: str | None = None) -> str:
    total = len(vms)
    total_pages = max(1, ceil(total / VMS_PER_PAGE))
    start = page * VMS_PER_PAGE
    end = start + VMS_PER_PAGE
    page_vms = vms[start:end]

    header = f"VM по запросу '{_esc(query)}' ({total}, стр. {page + 1}/{total_pages})"
    lines = [_section_header(header, domain), ""]

    for i, vm in enumerate(page_vms, start=start + 1):
        name = vm.get("Name", "?")
        power = vm.get("PowerState", "?")
        cpu = vm.get("NumCPU", "?")
        ram = vm.get("MemoryGB", "?")
        host = vm.get("VMHost", "")
        icon = _power_icon(power)
        lines.append(
            f"  {i}. [{icon}] <code>{_esc(name)}</code>\n"
            f"      CPU: {cpu} | RAM: {ram}GB | Host: {_esc(host)}"
        )

    if not page_vms:
        lines.append("  (нет виртуальных машин)")

    return "\n".join(lines)


def _build_vms_kb(vms: list, page: int, query: str = "") -> InlineKeyboardMarkup:
    total = len(vms)
    total_pages = max(1, ceil(total / VMS_PER_PAGE))
    start = page * VMS_PER_PAGE
    end = start + VMS_PER_PAGE
    page_vms = vms[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    row: list[InlineKeyboardButton] = []
    for vm in page_vms:
        name = vm.get("Name", "?")
        h = _h(name)
        power = vm.get("PowerState", "?")
        icon = _power_icon(power)
        btn_text = f"[{icon}] {name}"
        if len(btn_text) > 30:
            btn_text = btn_text[:27] + "..."
        row.append(InlineKeyboardButton(text=btn_text, callback_data=f"vm:{h}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        prefix = f"vmq:{query[:15]}" if query else "vmp"
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"{prefix}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"{prefix}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# Search pagination
@router.callback_query(F.data.regexp(r"^vmp:(\d+)$"))
async def callback_vms_page(callback: CallbackQuery, state: FSMContext) -> None:
    page = int((callback.data or "").split(":")[1])
    await callback.answer()
    data = await state.get_data()
    vms = data.get("vms_data", [])
    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_vms_text(vms, page, domain=domain),
        parse_mode="HTML",
        reply_markup=_build_vms_kb(vms, page),
    )


@router.callback_query(F.data.regexp(r"^vmq:.+:\d+$"))
async def callback_vms_search_page(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    query = parts[1]
    page = int(parts[2])
    await callback.answer()
    data = await state.get_data()
    vms = data.get("vms_data", [])
    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_vms_text(vms, page, query, domain),
        parse_mode="HTML",
        reply_markup=_build_vms_kb(vms, page, query),
    )


# ── VM detail ──────────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^vm:[a-f0-9]{8}$"))
async def callback_vm_detail(callback: CallbackQuery, state: FSMContext) -> None:
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    vm_name = _resolve(data, "vms_cache", hash8)
    if not vm_name:
        await callback.answer("VM не найдена.", show_alert=True)
        return

    vms = data.get("vms_data", [])
    info = next((v for v in vms if v.get("Name") == vm_name), {})

    power = info.get("PowerState", "Unknown")
    cpu = info.get("NumCPU", "?")
    ram = info.get("MemoryGB", "?")
    disk = info.get("UsedSpaceGB", "?")
    host = info.get("VMHost", "N/A")
    os_name = info.get("GuestOS", "N/A")
    notes = info.get("Notes", "") or ""

    domain = data.get("domain")
    text = (
        f"<b>VM: {_esc(vm_name)}</b>\n"
        f"{_domain_line(domain)}\n\n"
        f"Статус:  {_power_icon(power)}\n"
        f"CPU:     {cpu} vCPU\n"
        f"RAM:     {ram} GB\n"
        f"Диск:    {disk} GB\n"
        f"Host:    <code>{_esc(host)}</code>\n"
        f"OS:      {_esc(os_name)}\n"
    )
    if notes:
        text += f"Заметки: {_esc(notes[:200])}\n"

    kb = _build_vm_detail_kb(vm_name, power, data)

    await safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=kb)  # type: ignore[union-attr]


def _build_vm_detail_kb(vm_name: str, power_state: str, state_data: dict) -> InlineKeyboardMarkup:
    h = _h(vm_name)
    rows: list[list[InlineKeyboardButton]] = []

    if power_state == "PoweredOn":
        rows.append([
            InlineKeyboardButton(text="Выключить", callback_data=f"vmpwr:{h}:shutdown"),
            InlineKeyboardButton(text="Перезагрузить", callback_data=f"vmpwr:{h}:restart"),
        ])
        rows.append([
            InlineKeyboardButton(text="Force Stop", callback_data=f"vmpwr:{h}:stop"),
        ])
    elif power_state == "PoweredOff":
        rows.append([
            InlineKeyboardButton(text="Включить", callback_data=f"vmpwr:{h}:start"),
        ])

    # Back navigation — either to host or search
    host_hash = state_data.get("vms_host_hash")
    if host_hash:
        rows.append([InlineKeyboardButton(text="← К хосту", callback_data=f"vch:{host_hash}:0")])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    return InlineKeyboardMarkup(inline_keyboard=rows)


# ── Power actions ──────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^vmpwr:[a-f0-9]{8}:(start|stop|restart|shutdown)$"))
async def callback_vm_power_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    action = parts[2]
    await callback.answer()

    data = await state.get_data()
    vm_name = _resolve(data, "vms_cache", hash8)
    if not vm_name:
        await callback.answer("VM не найдена.", show_alert=True)
        return

    action_labels = {
        "start": "Включить",
        "stop": "Force Stop (принудительно)",
        "restart": "Перезагрузить (guest)",
        "shutdown": "Выключить (guest)",
    }

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"Да, {action_labels[action].lower()}",
                callback_data=f"vmpwr_ok:{hash8}:{action}",
            ),
            InlineKeyboardButton(text="Отмена", callback_data=f"vm:{hash8}"),
        ],
    ])

    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"{action_labels[action]} <b>{_esc(vm_name)}</b>?\n"
        f"{_domain_line(domain)}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^vmpwr_ok:[a-f0-9]{8}:(start|stop|restart|shutdown)$"))
async def callback_vm_power_exec(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    action = parts[2]
    await callback.answer()

    data = await state.get_data()
    vm_name = _resolve(data, "vms_cache", hash8)
    if not vm_name:
        await callback.answer("VM не найдена.", show_alert=True)
        return

    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Выполняю: {_esc(vm_name)}...\n"
        f"{_domain_line(domain)}",
        parse_mode="HTML",
    )

    result = await ad.vm_power(vm_name, action)

    action_labels = {
        "start": "Включение", "stop": "Force Stop",
        "restart": "Перезагрузка", "shutdown": "Выключение",
    }

    if result.success:
        new_state = (result.data or {}).get("NewState", "?")
        text = format_operation_success(
            f"{action_labels[action]} <b>{_esc(vm_name)}</b>",
            f"Статус: {_power_icon(new_state)}",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            f"VM {action_labels[action]}",
            f"VM: {vm_name}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "vm_power",
            f"vm={vm_name} action={action}",
            True,
            None,
            None,
        )
        # Update cached state
        vms = data.get("vms_data", [])
        for v in vms:
            if v.get("Name") == vm_name:
                v["PowerState"] = new_state
                break
        await state.update_data(vms_data=vms)
    else:
        text = format_operation_error(action_labels[action], result.error or "Неизвестная ошибка")
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "vm_power",
            f"vm={vm_name} action={action}",
            False,
            result.error,
            None,
        )

    text = f"{_domain_line(domain)}\n{text}"

    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="← К VM", callback_data=f"vm:{hash8}")],
    ]
    host_hash = data.get("vms_host_hash")
    if host_hash:
        rows.append([InlineKeyboardButton(text="← К хосту", callback_data=f"vch:{host_hash}:0")])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text, parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


# ── Noop callback ──────────────────────────────────────────────


@router.callback_query(F.data == "noop")
async def callback_noop(callback: CallbackQuery) -> None:
    await callback.answer()
