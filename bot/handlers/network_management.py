"""Network tools (nmap scan) for sysadmin menu."""

from __future__ import annotations

from datetime import datetime
import asyncio
import socket
import ipaddress
import re

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import BASE_DIR, settings, DOMAINS
from bot.services.ad_service import ADService
from bot.services.glpi_service import GLPIService
from bot.services.network_scan import run_scan, run_masscan
from bot.services.network_passive import get_arp_hosts
from bot.services.network_inventory import (
    upsert_hosts,
    update_ports,
    update_hostname,
    list_port_history,
    toggle_tag,
    add_tag,
    list_tags,
    add_scan_run,
    list_scan_runs,
    get_host,
    list_hosts_filtered,
    count_hosts_filtered,
    list_all_hosts,
    set_excluded,
    list_excluded,
    list_new_hosts,
    search_hosts,
    segment_stats,
    upsert_enrich,
    get_enrich,
    enrich_summary,
    count_hosts,
)
from bot.utils.helpers import _esc, resolve_domains
from bot.utils.telegram import safe_edit_text

router = Router(name="network_management")

DEFAULT_MODE = "standard"  # top-1000 ports
DEFAULT_SPEED = "medium"   # T3

# Global scan control flag (manual + autoscan)
SCAN_STOP_EVENT = asyncio.Event()

ENRICH_TTL_SECONDS = 300
_ENRICH_CACHE: dict[str, tuple[float, list[str]]] = {}
_ENRICH_INFLIGHT: set[str] = set()


class NetworkFSM(StatesGroup):
    waiting_host_add = State()
    waiting_host_search = State()

def _load_segments() -> list[dict[str, str]]:
    """Load network segments from NETWORK_SEGMENTS env var (JSON array).

    Expected format: [{"key": "office", "label": "Office", "cidr": "192.168.1.0/24"}, ...]
    """
    import json
    import os

    raw = os.getenv("NETWORK_SEGMENTS", "").strip()
    if raw:
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            pass
    return [
        {"key": "lan", "label": "LAN", "cidr": "192.168.1.0/24"},
    ]


def _load_supernet() -> str:
    import os
    return os.getenv("NETWORK_SUPERNET", "10.0.0.0/8").strip()


SEGMENTS = _load_segments()
ALL_SEGMENT = {"key": "all", "label": "Все сегменты", "cidr": _load_supernet()}

HOST_FILTERS = {
    "all": None,
    "active": 0,
    "excluded": 1,
}

TAG_LABELS = {
    "server": "Сервер",
    "computer": "Компьютер",
    "printer": "Принтер",
    "camera": "Камера",
    "switch": "Коммутатор",
    "router": "Маршрутизатор",
    "terminal_servers": "Серверы терминалов",
    "sql_servers": "Серверы SQL",
    "1c_servers": "Серверы 1С",
}


def _mode_label(mode: str) -> str:
    return {
        "fast": "Быстрый",
        "standard": "Стандарт",
        "deep": "Глубокий",
        "all": "Все",
    }.get(mode, "Стандарт")


def _speed_label(speed: str) -> str:
    return {
        "gentle": "Щадящая",
        "medium": "Средняя",
        "aggressive": "Агрессивная",
    }.get(speed, "Средняя")


def _filter_label(key: str) -> str:
    return {
        "all": "Все",
        "active": "Активные",
        "excluded": "Исключённые",
    }.get(key, "Все")


def _category_label(tag: str) -> str:
    if tag == "all":
        return "Все хосты"
    return TAG_LABELS.get(tag, tag)


def _segment_label_by_key(key: str) -> str:
    if key == "all":
        return ALL_SEGMENT["label"]
    seg = _get_segment(key)
    return seg["label"] if seg else "?"


def _segment_filter_value(key: str | None) -> str | None:
    if not key or key == "all":
        return None
    seg = _get_segment(key)
    return seg["label"] if seg else None


def _menu_text(segment: dict | None, mode: str, speed: str) -> str:
    if segment:
        sel = f"<code>{_esc(segment['cidr'])}</code> — {_esc(segment['label'])}"
    else:
        sel = "<i>не выбран</i>"
    return (
        "<b>Сисадминство — Сеть</b>\n"
        f"Сегмент: {sel}\n"
        f"Режим: <b>{_mode_label(mode)}</b> | Скорость: <b>{_speed_label(speed)}</b>"
    )


def _menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧭 Выбрать сегмент", callback_data="net:segments")],
        [InlineKeyboardButton(text="🎛️ Пресеты", callback_data="net:presets")],
        [InlineKeyboardButton(text="🛰️ Дискавери (ping sweep)", callback_data="net:discover")],
        [InlineKeyboardButton(text="🔍 Порт‑скан", callback_data="net:scan")],
        [InlineKeyboardButton(text="🧩 Комбо (Passive + Scan)", callback_data="net:combo")],
        [InlineKeyboardButton(text="📡 Пассивный инвентарь", callback_data="net:passive")],
        [InlineKeyboardButton(text="🖥 Компьютеры", callback_data="net:hostcat:computer")],
        [InlineKeyboardButton(text="🖨 Принтеры", callback_data="net:hostcat:printer")],
        [InlineKeyboardButton(text="🗄 Серверы", callback_data="net:hostcat:server")],
        [InlineKeyboardButton(text="🌐 Все хосты", callback_data="net:hostcat:all")],
        [InlineKeyboardButton(text="🆕 Новые за сутки", callback_data="net:new24")],
        [InlineKeyboardButton(text="📊 Сводка сегментов", callback_data="net:summary")],
        [InlineKeyboardButton(text="🧩 Отчёт источников", callback_data="net:enrichreport")],
        [InlineKeyboardButton(text="🔄 Обновить DNS", callback_data="net:dns")],
        [InlineKeyboardButton(text="🧭 Переклассифицировать хосты", callback_data="net:reclass")],
        [InlineKeyboardButton(text="⛔ Остановить все сканы", callback_data="net:stopscans")],
        [InlineKeyboardButton(text="➕ Добавить хост", callback_data="net:add")],
        [InlineKeyboardButton(text="🗄️ Архив сканов", callback_data="net:last")],
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ])


def _segments_kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"{ALL_SEGMENT['label']} ({ALL_SEGMENT['cidr']})", callback_data="net:seg:all")]]
    for s in SEGMENTS:
        rows.append([InlineKeyboardButton(text=f"{s['label']} ({s['cidr']})", callback_data=f"net:seg:{s['key']}")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="menu:network")])
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _hosts_segments_kb(tag_key: str | None = None) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"{ALL_SEGMENT['label']}", callback_data="net:hostsseg:all")]]
    for s in SEGMENTS:
        rows.append([InlineKeyboardButton(text=s["label"], callback_data=f"net:hostsseg:{s['key']}")])
    rows.append([InlineKeyboardButton(text="🔎 Поиск", callback_data="net:hostsearch")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="menu:network")])
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _hosts_category_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🖥 Компьютеры", callback_data="net:hostcat:computer")],
        [InlineKeyboardButton(text="🖨 Принтеры", callback_data="net:hostcat:printer")],
        [InlineKeyboardButton(text="🗄 Серверы", callback_data="net:hostcat:server")],
        [InlineKeyboardButton(text="🌐 Все хосты", callback_data="net:hostcat:all")],
        [InlineKeyboardButton(text="🔎 Поиск", callback_data="net:hostsearch")],
        [InlineKeyboardButton(text="← Назад", callback_data="menu:network")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _presets_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="⚡ Быстрый", callback_data="net:mode:fast")],
        [InlineKeyboardButton(text="✅ Стандарт", callback_data="net:mode:standard")],
        [InlineKeyboardButton(text="🧪 Глубокий", callback_data="net:mode:deep")],
        [InlineKeyboardButton(text="♾️ Все (max)", callback_data="net:mode:all")],
        [InlineKeyboardButton(text="← Назад", callback_data="menu:network")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _get_segment(key: str) -> dict | None:
    if key == "all":
        return ALL_SEGMENT
    for s in SEGMENTS:
        if s["key"] == key:
            return s
    return None


def _segment_list(key: str | None) -> list[dict]:
    if key == "all":
        return SEGMENTS
    seg = _get_segment(key or "")
    return [seg] if seg and seg.get("key") != "all" else []


def _segment_label_for_ip(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ""
    for seg in SEGMENTS:
        try:
            net = ipaddress.ip_network(seg["cidr"], strict=False)
        except ValueError:
            continue
        if addr in net:
            return seg["label"]
    if ip.startswith("10."):
        return ALL_SEGMENT["label"]
    return ""


def _port_service(port: int) -> str:
    return {
        20: "ftp-data",
        21: "ftp",
        22: "ssh",
        23: "telnet",
        25: "smtp",
        53: "dns",
        67: "dhcp",
        68: "dhcp",
        80: "http",
        88: "kerberos",
        110: "pop3",
        111: "rpc",
        123: "ntp",
        135: "rpc",
        139: "netbios",
        143: "imap",
        389: "ldap",
        443: "https",
        445: "smb",
        465: "smtps",
        587: "smtp",
        636: "ldaps",
        993: "imaps",
        995: "pop3s",
        1433: "mssql",
        1434: "mssql",
        1521: "oracle",
        2049: "nfs",
        2375: "docker",
        2376: "docker",
        3306: "mysql",
        3389: "rdp",
        5432: "postgres",
        5985: "winrm",
        5986: "winrm",
        6379: "redis",
        8080: "http-alt",
        8443: "https-alt",
        27017: "mongodb",
    }.get(port, "unknown")


def _split_ports(ports: list[str]) -> tuple[list[str], list[str]]:
    known: list[str] = []
    unknown: list[str] = []
    for p in ports:
        try:
            num = int(p.split("/")[0])
        except Exception:
            num = None
        if num is None:
            unknown.append(p)
            continue
        service = _port_service(num)
        if service == "unknown":
            unknown.append(p)
        else:
            known.append(f"{p}/{service}")
    return known, unknown


def _format_ports(ports: list[str]) -> str:
    if not ports:
        return ""
    known, unknown = _split_ports(ports)
    items = list(known)
    items.extend([f"{p} ⚠️ неизвестно" for p in unknown])
    return ", ".join(items)


def _auto_tags_for_hostname(hostname: str) -> list[str]:
    name = hostname.upper()
    tags: list[str] = []
    if name.startswith("PC-"):
        tags.append("computer")
        if name.startswith("PC-PLK-"):
            tags.append("plk")
        if name.startswith("PC-RUB"):
            tags.append("rub")
        if name.startswith("PC-MOR"):
            tags.append("mor")
    if name.startswith("PRN-"):
        tags.append("printer")
        if name.startswith("PRN-PLK-"):
            tags.append("plk")
        if name.startswith("PRN-RUB"):
            tags.append("rub")
        if name.startswith("PRN-MOR"):
            tags.append("mor")
    return tags


def _short_hostname(hostname: str) -> str:
    if not hostname:
        return ""
    return hostname.split(".", 1)[0]


async def _fetch_ad_info(hostname: str) -> list[str]:
    if not hostname:
        return []
    short = _short_hostname(hostname)
    ad = ADService()
    for domain in resolve_domains("all"):
        try:
            data, err = await asyncio.wait_for(ad.get_computer(short, server=domain), timeout=4)
        except Exception:
            continue
        if err or not data:
            continue
        label = DOMAINS.get(domain, {}).get("label", domain)
        lines = [f"<b>AD ({_esc(label)})</b>"]
        lines.append(f"Имя: <code>{_esc(data.get('Name', short))}</code>")
        if data.get("DNSHostName"):
            lines.append(f"DNS: <code>{_esc(data.get('DNSHostName'))}</code>")
        if data.get("OperatingSystem"):
            lines.append(f"OS: {_esc(data.get('OperatingSystem'))}")
        if data.get("Enabled") is not None:
            lines.append(f"Включён: {'Да' if data.get('Enabled') else 'Нет'}")
        if data.get("IPv4Address"):
            lines.append(f"IPv4: <code>{_esc(data.get('IPv4Address'))}</code>")
        if data.get("LastLogonDate"):
            lines.append(f"Последний вход: {_esc(data.get('LastLogonDate'))}")
        if data.get("Description"):
            lines.append(f"Описание: {_esc(data.get('Description'))}")
        return lines
    return []


async def _fetch_vcenter_info(hostname: str) -> list[str]:
    if not hostname or not settings.vcenter.server:
        return []
    short = _short_hostname(hostname)
    ad = ADService()
    try:
        data, err = await asyncio.wait_for(ad.get_vms(short), timeout=5)
    except Exception:
        return []
    if err or not data:
        return []
    vms = data.get("VMs", []) if isinstance(data, dict) else []
    if not vms:
        return []
    lines = ["<b>vCenter</b>"]
    for vm in vms[:3]:
        name = vm.get("Name", "")
        state = vm.get("PowerState", "")
        host = vm.get("VMHost", "")
        lines.append(f"• {name} — {state} ({host})")
    if len(vms) > 3:
        lines.append(f"... и ещё {len(vms) - 3}")
    return lines


async def _fetch_glpi_info(host: str, hostname: str) -> list[str]:
    if not settings.glpi.url or not settings.glpi.user:
        return []
    query = _short_hostname(hostname) or host
    if not query:
        return []
    glpi = GLPIService()
    lines: list[str] = []

    is_ip = bool(re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", query))

    try:
        if is_ip:
            comps, _err = await asyncio.wait_for(glpi.search_computers_by_ip(query, limit=3), timeout=6)
        else:
            comps, _err = await asyncio.wait_for(glpi.search_computers(query, limit=3), timeout=5)
    except Exception:
        comps = None
    if comps:
        lines.append("<b>GLPI (Компьютеры)</b>")
        for c in comps:
            name = c.get("name", "")
            cid = c.get("id", "?")
            os_name = c.get("os", "")
            lines.append(f"• {name} (ID {cid}) {os_name}")

    try:
        if is_ip:
            printers, _err2 = await asyncio.wait_for(glpi.search_printers_by_ip(query, limit=3), timeout=6)
        else:
            printers, _err2 = await asyncio.wait_for(glpi.search_printers(query, limit=3), timeout=5)
    except Exception:
        printers = None
    if printers:
        lines.append("<b>GLPI (Принтеры)</b>")
        for p in printers:
            name = p.get("name", "")
            pid = p.get("id", "?")
            loc = p.get("location", "")
            lines.append(f"• {name} (ID {pid}) {loc}")
    return lines


async def _refresh_enrich_cache(host: str, hostname: str) -> None:
    if host in _ENRICH_INFLIGHT:
        return
    _ENRICH_INFLIGHT.add(host)
    try:
        tasks = [
            _fetch_ad_info(hostname),
            _fetch_vcenter_info(hostname),
            _fetch_glpi_info(host, hostname),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        lines: list[str] = []
        flags = {"ad": 0, "vcenter": 0, "glpi": 0}
        for idx, res in enumerate(results):
            if isinstance(res, list) and res:
                if lines:
                    lines.append("")
                lines.extend(res)
                if idx == 0:
                    flags["ad"] = 1
                elif idx == 1:
                    flags["vcenter"] = 1
                elif idx == 2:
                    flags["glpi"] = 1
        _ENRICH_CACHE[host] = (asyncio.get_running_loop().time(), lines)
        await upsert_enrich(host, flags["ad"], flags["glpi"], flags["vcenter"])
    finally:
        _ENRICH_INFLIGHT.discard(host)


async def _enrich_host_lines(host: str, hostname: str) -> list[str]:
    if not hostname and not host:
        return []
    now = asyncio.get_running_loop().time()
    cached = _ENRICH_CACHE.get(host)
    if cached and now - cached[0] < ENRICH_TTL_SECONDS:
        return cached[1]
    if cached:
        asyncio.create_task(_refresh_enrich_cache(host, hostname))
        return cached[1]
    await _refresh_enrich_cache(host, hostname)
    cached = _ENRICH_CACHE.get(host)
    return cached[1] if cached else []


async def refresh_enrich_for_all(limit: int = 500, only_active: bool = True) -> None:
    rows = await list_all_hosts()
    if not rows:
        return
    count = 0
    for host, _segment, excluded, _fs, _ls, hostname in rows:
        if SCAN_STOP_EVENT.is_set():
            break
        if only_active and excluded:
            continue
        if not hostname:
            try:
                hostname = await asyncio.wait_for(
                    asyncio.to_thread(socket.gethostbyaddr, host),
                    timeout=2.0,
                )
                hostname = hostname[0]
                await update_hostname(host, hostname)
            except Exception:
                hostname = ""
        await _refresh_enrich_cache(host, hostname)
        count += 1
        if count >= limit:
            break
        await asyncio.sleep(0.1)


@router.message(Command("net", "network"))
async def cmd_network(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    segment = _get_segment(data.get("net_segment", "")) if data else None
    mode = data.get("net_mode", DEFAULT_MODE)
    speed = data.get("net_speed", DEFAULT_SPEED)
    await message.answer(_menu_text(segment, mode, speed), parse_mode="HTML", reply_markup=_menu_kb())


@router.message(Command("netlast"))
async def cmd_netlast(message: Message) -> None:
    rows = await list_scan_runs(limit=1)
    if not rows:
        await message.answer("Архив пуст.")
        return
    ts, segment, mode, speed, summary = rows[0]
    t = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    await message.answer(
        f"<b>Последний скан</b>\n{t} | {segment} | {mode}/{speed}\n\n{summary}",
        parse_mode="HTML",
    )


@router.callback_query(F.data == "net:add")
async def callback_add_host(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(NetworkFSM.waiting_host_add)
    await safe_edit_text(callback.message, "Введите IP хоста (например 10.55.0.10):", parse_mode="HTML")  # type: ignore[union-attr]


@router.message(NetworkFSM.waiting_host_add)
async def fsm_add_host(message: Message, state: FSMContext) -> None:
    ip = (message.text or "").strip()
    supernet = ALL_SEGMENT["cidr"]
    # Basic validation: IP should be in the configured supernet range
    supernet_prefix = supernet.split(".")[0] + "."
    if not ip.startswith(supernet_prefix):
        await message.answer(f"Нужен IP из сети {supernet}.")
        return
    label = _segment_label_for_ip(ip) or "manual"
    await upsert_hosts([ip], label)
    try:
        hostname = socket.gethostbyaddr(ip)[0]
        await update_hostname(ip, hostname)
        for tag in _auto_tags_for_hostname(hostname):
            await add_tag(ip, tag)
    except Exception:
        pass
    await state.set_state(None)
    await message.answer(f"Хост добавлен: <code>{_esc(ip)}</code>", parse_mode="HTML")


@router.callback_query(F.data == "menu:network")
async def callback_menu_network(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    segment = _get_segment(data.get("net_segment", "")) if data else None
    mode = data.get("net_mode", DEFAULT_MODE)
    speed = data.get("net_speed", DEFAULT_SPEED)
    await safe_edit_text(callback.message, _menu_text(segment, mode, speed), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "net:segments")
async def callback_segments(callback: CallbackQuery) -> None:
    await callback.answer()
    await safe_edit_text(callback.message, "<b>Выберите сегмент</b>", parse_mode="HTML", reply_markup=_segments_kb())  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:seg:[a-z0-9]+$"))
async def callback_segment_select(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    key = (callback.data or "").split(":")[2]
    segment = _get_segment(key)
    if not segment:
        await callback.answer("Сегмент не найден.", show_alert=True)
        return
    await state.update_data(net_segment=key)
    data = await state.get_data()
    mode = data.get("net_mode", DEFAULT_MODE)
    speed = data.get("net_speed", DEFAULT_SPEED)
    await safe_edit_text(callback.message, _menu_text(segment, mode, speed), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "net:presets")
async def callback_presets(callback: CallbackQuery) -> None:
    await callback.answer()
    await safe_edit_text(callback.message, "<b>Пресеты сканирования</b>", parse_mode="HTML", reply_markup=_presets_kb())  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:mode:(fast|standard|deep|all)$"))
async def callback_preset_select(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    mode = (callback.data or "").split(":")[2]
    await state.update_data(net_mode=mode)
    data = await state.get_data()
    segment = _get_segment(data.get("net_segment", "")) if data else None
    speed = data.get("net_speed", DEFAULT_SPEED)
    await safe_edit_text(callback.message, _menu_text(segment, mode, speed), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


def _scan_summary(parsed: dict[str, list[str]], limit: int = 20) -> str:
    if not parsed:
        return "<i>Открытых портов не найдено.</i>"
    lines = ["<b>Результаты (частично):</b>"]
    for i, (host, ports) in enumerate(parsed.items()):
        if i >= limit:
            lines.append(f"... и ещё {len(parsed) - limit}")
            break
        if ports:
            lines.append(f"<code>{_esc(host)}</code>: {_format_ports(ports)}")
        else:
            lines.append(f"<code>{_esc(host)}</code>")
    return "\n".join(lines)


def _display_host(host: str, hostname: str) -> str:
    if hostname:
        return f"{hostname} ({host})"
    return host


def _hosts_text(
    rows: list[tuple[str, str, int, int, int, str]],
    total: int,
    page: int,
    per_page: int,
    segment_label: str,
    filter_label: str,
    category_label: str,
) -> str:
    total_pages = max(1, (total + per_page - 1) // per_page)
    lines = [
        f"<b>{_esc(category_label)}</b> — {total}, стр. {page + 1}/{total_pages}",
        f"Сегмент: <b>{_esc(segment_label)}</b> | Фильтр: <b>{_esc(filter_label)}</b>",
        "",
    ]
    for host, segment, excluded, _fs, _ls, hostname in rows:
        mark = "🚫" if excluded else "✅"
        seg = segment or "?"
        disp = _display_host(host, hostname)
        lines.append(f"{mark} <code>{_esc(disp)}</code> — {seg}")
    if not rows:
        lines.append("(пока пусто)")
    return "\n".join(lines)


def _tags_kb(host: str, tags: list[str]) -> InlineKeyboardMarkup:
    presets = [
        "server",
        "terminal_servers",
        "sql_servers",
        "1c_servers",
        "computer",
        "printer",
        "camera",
        "switch",
        "router",
        "plk",
        "rub",
        "mor",
    ]
    rows = []
    for t in presets:
        mark = "✅" if t in tags else "➕"
        label = TAG_LABELS.get(t, t)
        rows.append([InlineKeyboardButton(text=f"{mark} {label}", callback_data=f"net:tag:{host}:{t}")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data=f"net:host:{host}")])
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _hosts_kb(
    rows: list[tuple[str, str, int, int, int, str]],
    segment_key: str,
    filter_key: str,
    tag: str,
    page: int,
    per_page: int,
    total: int,
) -> InlineKeyboardMarkup:
    total_pages = max(1, (total + per_page - 1) // per_page)
    buttons = []
    for host, _segment, _excluded, _fs, _ls, hostname in rows:
        disp = _display_host(host, hostname)
        buttons.append([InlineKeyboardButton(text=f"ℹ️ {disp}", callback_data=f"net:host:{host}")])

    filter_row = [
        InlineKeyboardButton(
            text=f"{'✅' if filter_key == 'active' else ''} Активные".strip(),
            callback_data=f"net:hostslist:{segment_key}:active:{tag}:0",
        ),
        InlineKeyboardButton(
            text=f"{'✅' if filter_key == 'all' else ''} Все".strip(),
            callback_data=f"net:hostslist:{segment_key}:all:{tag}:0",
        ),
        InlineKeyboardButton(
            text=f"{'✅' if filter_key == 'excluded' else ''} Исключённые".strip(),
            callback_data=f"net:hostslist:{segment_key}:excluded:{tag}:0",
        ),
    ]
    buttons.append(filter_row)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀", callback_data=f"net:hostslist:{segment_key}:{filter_key}:{tag}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="▶", callback_data=f"net:hostslist:{segment_key}:{filter_key}:{tag}:{page + 1}"))
    if nav:
        buttons.append(nav)

    buttons.append([InlineKeyboardButton(text="🧭 Сменить сегмент", callback_data="net:hosts")])
    buttons.append([InlineKeyboardButton(text="🧩 Категории", callback_data="net:hosts")])
    buttons.append([InlineKeyboardButton(text="← Назад", callback_data="menu:network")])
    buttons.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _trim_msg(text: str, limit: int = 3900) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


async def _export_to_channel(bot, caption: str) -> None:
    channel_id = settings.bot.tegridy_farms_channel_id
    if not channel_id:
        return
    try:
        await bot.send_message(channel_id, _trim_msg(caption), parse_mode="HTML")
    except Exception:
        pass


async def _run_scan(callback: CallbackQuery, state: FSMContext, discovery_only: bool) -> None:
    if SCAN_STOP_EVENT.is_set():
        await callback.answer("Сканы остановлены.", show_alert=True)
        return

    data = await state.get_data()
    key = data.get("net_segment") if data else None
    segments = _segment_list(key)
    if not segments:
        await callback.answer("Сначала выберите сегмент.", show_alert=True)
        return

    mode = data.get("net_mode", DEFAULT_MODE)
    speed = data.get("net_speed", DEFAULT_SPEED)

    excluded = set(await list_excluded())

    for seg in segments:
        cidr = seg["cidr"]
        label = seg["label"]
        await safe_edit_text(callback.message, f"Сканирую <code>{_esc(cidr)}</code>...", parse_mode="HTML")  # type: ignore[union-attr]

        ok, raw, open_ports, up_hosts = await run_scan(cidr, mode=mode, speed=speed, discovery_only=discovery_only)
        if not ok:
            await safe_edit_text(callback.message, f"Ошибка сканирования: <b>{_esc(raw)}</b>", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
            return

        # Update inventory (segment by IP)
        seen_hosts = set(up_hosts) | set(open_ports.keys())
        if seen_hosts:
            grouped: dict[str, list[str]] = {}
            for host in seen_hosts:
                seg_label = _segment_label_for_ip(host) or label
                grouped.setdefault(seg_label, []).append(host)
            for seg_label, items in grouped.items():
                await upsert_hosts(items, seg_label)
        for host, ports in open_ports.items():
            await update_ports(host, ports)

        # Filter excluded
        filtered = {h: p for h, p in open_ports.items() if h not in excluded}

        summary = _scan_summary(filtered)
        await safe_edit_text(callback.message, summary, parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]

        await add_scan_run(label, mode, speed, summary)
        await _export_to_channel(
            callback.bot,
            f"🛰️ Скан: <b>{_esc(label)}</b> ({_esc(cidr)})\n{summary}",
        )


async def _run_masscan(callback: CallbackQuery, state: FSMContext) -> None:
    if SCAN_STOP_EVENT.is_set():
        await callback.answer("Сканы остановлены.", show_alert=True)
        return

    data = await state.get_data()
    key = data.get("net_segment") if data else None
    segments = _segment_list(key)
    if not segments:
        await callback.answer("Сначала выберите сегмент.", show_alert=True)
        return

    speed = data.get("net_speed", DEFAULT_SPEED)
    excluded = set(await list_excluded())

    for seg in segments:
        cidr = seg["cidr"]
        label = seg["label"]
        await safe_edit_text(callback.message, f"Masscan: <code>{_esc(cidr)}</code>...", parse_mode="HTML")  # type: ignore[union-attr]

        ok, raw, open_ports, up_hosts = await run_masscan(cidr, speed=speed)
        if not ok:
            await safe_edit_text(callback.message, f"Ошибка masscan: <b>{_esc(raw)}</b>", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
            return

        seen_hosts = set(up_hosts) | set(open_ports.keys())
        if seen_hosts:
            grouped: dict[str, list[str]] = {}
            for host in seen_hosts:
                seg_label = _segment_label_for_ip(host) or label
                grouped.setdefault(seg_label, []).append(host)
            for seg_label, items in grouped.items():
                await upsert_hosts(items, seg_label)
        for host, ports in open_ports.items():
            await update_ports(host, ports)

        filtered = {h: p for h, p in open_ports.items() if h not in excluded}
        summary = _scan_summary(filtered)
        await safe_edit_text(callback.message, summary, parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]

        await add_scan_run(label, "masscan", speed, summary)
        await _export_to_channel(
            callback.bot,
            f"⚡ Masscan: <b>{_esc(label)}</b> ({_esc(cidr)})\n{summary}",
        )


async def _run_passive(callback: CallbackQuery, state: FSMContext) -> None:
    if SCAN_STOP_EVENT.is_set():
        await callback.answer("Сканы остановлены.", show_alert=True)
        return

    data = await state.get_data()
    key = data.get("net_segment") if data else None
    segment = _get_segment(key or "")

    hosts = await get_arp_hosts()
    if not hosts:
        await safe_edit_text(callback.message, "Пассивный инвентарь пуст.", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return

    if segment and segment.get("key") != "all":
        label = segment["label"]
        filtered = [h for h in hosts if _segment_label_for_ip(h) == label]
        if filtered:
            await upsert_hosts(filtered, label)
    else:
        grouped: dict[str, list[str]] = {}
        for h in hosts:
            label = _segment_label_for_ip(h) or "passive"
            grouped.setdefault(label, []).append(h)
        for label, items in grouped.items():
            await upsert_hosts(items, label)

    excluded = set(await list_excluded())
    visible = [h for h in hosts if h not in excluded]

    summary = _scan_summary({h: [] for h in visible})
    await safe_edit_text(callback.message, summary, parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]

    await add_scan_run("passive", "passive", "-", summary)
    await _export_to_channel(
        callback.bot,
        f"📡 Пассивный инвентарь\n{summary}",
    )


async def _run_combo(callback: CallbackQuery, state: FSMContext) -> None:
    await _run_passive(callback, state)
    await _run_scan(callback, state, discovery_only=False)


@router.callback_query(F.data == "net:stopscans")
async def callback_stop_scans(callback: CallbackQuery) -> None:
    await callback.answer()
    SCAN_STOP_EVENT.set()
    await safe_edit_text(
        callback.message,
        "⛔ Все сканы остановлены. Новые сканы не запустятся до перезапуска бота.",
        parse_mode="HTML",
        reply_markup=_menu_kb(),
    )  # type: ignore[union-attr]


@router.callback_query(F.data == "net:discover")
async def callback_discover(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await _run_scan(callback, state, discovery_only=True)


@router.callback_query(F.data == "net:scan")
async def callback_scan(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await _run_scan(callback, state, discovery_only=False)


@router.callback_query(F.data == "net:masscan")
async def callback_masscan(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await _run_masscan(callback, state)


@router.callback_query(F.data == "net:passive")
async def callback_passive(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await _run_passive(callback, state)


@router.callback_query(F.data == "net:combo")
async def callback_combo(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await _run_combo(callback, state)


@router.callback_query(F.data == "net:hosts")
async def callback_hosts_root(callback: CallbackQuery) -> None:
    await callback.answer()
    await safe_edit_text(
        callback.message,
        "<b>Выберите категорию</b>",
        parse_mode="HTML",
        reply_markup=_hosts_category_kb(),
    )  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:hostcat:(all|computer|printer|server)$"))
async def callback_hosts_category(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    tag = (callback.data or "").split(":")[2]
    await state.update_data(net_hosts_tag=tag)
    await safe_edit_text(
        callback.message,
        "<b>Выберите сегмент</b>",
        parse_mode="HTML",
        reply_markup=_hosts_segments_kb(tag),
    )  # type: ignore[union-attr]


@router.callback_query(F.data == "net:hostsearch")
async def callback_hosts_search(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(NetworkFSM.waiting_host_search)
    await safe_edit_text(
        callback.message,
        "Введите IP или часть DNS/имени хоста:",
        parse_mode="HTML",
    )  # type: ignore[union-attr]


@router.message(NetworkFSM.waiting_host_search)
async def fsm_hosts_search(message: Message, state: FSMContext) -> None:
    query = (message.text or "").strip()
    await state.set_state(None)
    if not query:
        await message.answer("Пустой запрос.")
        return

    rows = await search_hosts(query, limit=30)
    if not rows:
        await message.answer("Ничего не найдено.", reply_markup=_hosts_segments_kb())
        return

    updated_rows = []
    for host, segment, excluded, fs, ls, hostname in rows:
        seg_label = _segment_label_for_ip(host)
        if seg_label and seg_label != segment:
            await upsert_hosts([host], seg_label)
            segment = seg_label
        if not hostname:
            try:
                hostname = await asyncio.wait_for(
                    asyncio.to_thread(socket.gethostbyaddr, host),
                    timeout=2.0,
                )
                hostname = hostname[0]
                await update_hostname(host, hostname)
            except Exception:
                hostname = ""
        if hostname:
            for tag in _auto_tags_for_hostname(hostname):
                await add_tag(host, tag)
        updated_rows.append((host, segment, excluded, fs, ls, hostname))

    lines = [f"<b>Результаты поиска</b> — {len(updated_rows)}", ""]
    for host, segment, excluded, _fs, _ls, hostname in updated_rows:
        mark = "🚫" if excluded else "✅"
        disp = _display_host(host, hostname)
        seg = segment or "?"
        lines.append(f"{mark} <code>{_esc(disp)}</code> — {seg}")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"ℹ️ {_display_host(host, hostname)}", callback_data=f"net:host:{host}")]
            for host, _segment, _excluded, _fs, _ls, hostname in updated_rows
        ] + [
            [InlineKeyboardButton(text="← К сегментам", callback_data="net:hosts")],
            [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
        ]
    )

    await message.answer("\n".join(lines), parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.regexp(r"^net:hostsseg:[a-z0-9]+$"))
async def callback_hosts_segment(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    seg_key = (callback.data or "").split(":")[2]
    data = await state.get_data()
    tag = data.get("net_hosts_tag", "all")
    await _render_hosts_list(callback, state, seg_key, "active", tag, 0)


@router.callback_query(F.data.regexp(r"^net:hostslist:[a-z0-9]+:(all|active|excluded):(all|computer|printer|server):(\d+)$"))
async def callback_hosts_list(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    parts = (callback.data or "").split(":")
    seg_key = parts[2]
    filter_key = parts[3]
    tag = parts[4]
    page = int(parts[5])
    await _render_hosts_list(callback, state, seg_key, filter_key, tag, page)


@router.callback_query(F.data == "net:hostsback")
async def callback_hosts_back(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    seg_key = data.get("net_hosts_seg", "all")
    filter_key = data.get("net_hosts_filter", "active")
    tag = data.get("net_hosts_tag", "all")
    page = data.get("net_hosts_page", 0)
    await _render_hosts_list(callback, state, seg_key, filter_key, tag, page)


async def _render_hosts_list(
    callback: CallbackQuery,
    state: FSMContext,
    seg_key: str,
    filter_key: str,
    tag: str,
    page: int,
) -> None:
    per_page = 10
    segment_label = _segment_label_by_key(seg_key)
    segment_value = _segment_filter_value(seg_key)
    if filter_key not in HOST_FILTERS:
        filter_key = "all"
    excluded_value = HOST_FILTERS[filter_key]
    tag_value = None if tag == "all" else tag

    total = await count_hosts_filtered(segment_value, excluded_value, tag_value)
    rows = await list_hosts_filtered(segment_value, excluded_value, tag_value, offset=page * per_page, limit=per_page)

    updated_rows = []
    for host, segment, excluded, fs, ls, hostname in rows:
        seg_label = _segment_label_for_ip(host)
        if seg_label and seg_label != segment:
            await upsert_hosts([host], seg_label)
            segment = seg_label
        if not hostname:
            try:
                hostname = await asyncio.wait_for(
                    asyncio.to_thread(socket.gethostbyaddr, host),
                    timeout=2.0,
                )
                hostname = hostname[0]
                await update_hostname(host, hostname)
            except Exception:
                hostname = ""
        if hostname:
            for tag in _auto_tags_for_hostname(hostname):
                await add_tag(host, tag)
        updated_rows.append((host, segment, excluded, fs, ls, hostname))

    await state.update_data(
        net_hosts_seg=seg_key,
        net_hosts_filter=filter_key,
        net_hosts_tag=tag,
        net_hosts_page=page,
    )

    text = _hosts_text(
        updated_rows,
        total,
        page,
        per_page,
        segment_label=segment_label,
        filter_label=_filter_label(filter_key),
        category_label=_category_label(tag),
    )

    await safe_edit_text(
        callback.message,
        text,
        parse_mode="HTML",
        reply_markup=_hosts_kb(updated_rows, seg_key, filter_key, tag, page, per_page, total),
    )  # type: ignore[union-attr]


@router.callback_query(F.data == "net:new24")
async def callback_new24(callback: CallbackQuery) -> None:
    await callback.answer()
    since_ts = int(datetime.now().timestamp()) - 24 * 60 * 60
    rows = await list_new_hosts(since_ts, limit=100)
    if not rows:
        await safe_edit_text(callback.message, "Новых хостов за сутки нет.", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return
    lines = ["<b>Новые хосты за сутки</b>", ""]
    for host, segment, first_seen in rows:
        seg = segment or "?"
        ts = datetime.fromtimestamp(first_seen).strftime("%Y-%m-%d %H:%M")
        lines.append(f"<code>{_esc(host)}</code> — {seg} (с {ts})")
    await safe_edit_text(callback.message, "\n".join(lines), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "net:summary")
async def callback_summary(callback: CallbackQuery) -> None:
    await callback.answer()
    rows = await segment_stats()
    if not rows:
        await safe_edit_text(callback.message, "База пуста.", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return

    stats = {seg: (active, excluded, total) for seg, active, excluded, total in rows}
    known_labels = [s["label"] for s in SEGMENTS]

    lines = ["<b>Сводка по сегментам</b>", ""]
    for seg in SEGMENTS:
        label = seg["label"]
        active, excluded, total = stats.get(label, (0, 0, 0))
        lines.append(f"• {label}: всего {total}, активных {active}, исключённых {excluded}")

    unknown_total = 0
    unknown_active = 0
    unknown_excluded = 0
    for seg_label, (active, excluded, total) in stats.items():
        if seg_label not in known_labels:
            unknown_total += total
            unknown_active += active
            unknown_excluded += excluded
    if unknown_total:
        lines.append(f"• Неизвестные: всего {unknown_total}, активных {unknown_active}, исключённых {unknown_excluded}")

    await safe_edit_text(callback.message, "\n".join(lines), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "net:enrichreport")
async def callback_enrich_report(callback: CallbackQuery) -> None:
    await callback.answer()
    total_hosts = await count_hosts()
    total, ad_cnt, glpi_cnt, vc_cnt, none_cnt = await enrich_summary()

    lines = ["<b>Отчёт по источникам</b>", ""]
    lines.append(f"Всего хостов: {total_hosts}")
    lines.append(f"В базе обогащения: {total}")
    lines.append(f"AD: {ad_cnt}")
    lines.append(f"GLPI: {glpi_cnt}")
    lines.append(f"vCenter: {vc_cnt}")
    lines.append(f"Нет данных: {none_cnt}")

    await safe_edit_text(callback.message, "\n".join(lines), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "net:last")
async def callback_last(callback: CallbackQuery) -> None:
    await callback.answer()
    rows = await list_scan_runs(limit=5)
    if not rows:
        await safe_edit_text(callback.message, "Архив пуст.", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return
    lines = ["<b>Последние сканы</b>", ""]
    for ts, segment, mode, speed, _summary in rows:
        t = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        lines.append(f"- {t} | {segment} | {mode}/{speed}")
    await safe_edit_text(callback.message, "\n".join(lines), parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data == "net:dns")
async def callback_dns(callback: CallbackQuery) -> None:
    await callback.answer()
    rows = await list_all_hosts()
    if not rows:
        await safe_edit_text(callback.message, "База пуста.", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return
    ok = 0
    fail = 0
    for host, _segment, _excluded, _fs, _ls in rows:
        try:
            hostname = socket.gethostbyaddr(host)[0]
            await update_hostname(host, hostname)
            for tag in _auto_tags_for_hostname(hostname):
                await add_tag(host, tag)
            ok += 1
        except Exception:
            fail += 1
    await safe_edit_text(
        callback.message,
        f"DNS обновлён. Успешно: <b>{ok}</b>, Ошибок: <b>{fail}</b>",
        parse_mode="HTML",
        reply_markup=_menu_kb(),
    )


@router.callback_query(F.data == "net:reclass")
async def callback_reclass(callback: CallbackQuery) -> None:
    await callback.answer()
    rows = await list_all_hosts()
    if not rows:
        await safe_edit_text(callback.message, "База пуста.", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return

    updated = 0
    for host, segment, _excluded, _fs, _ls in rows:
        seg_label = _segment_label_for_ip(host)
        if seg_label and seg_label != segment:
            await upsert_hosts([host], seg_label)
            updated += 1
        try:
            hostname = socket.gethostbyaddr(host)[0]
            await update_hostname(host, hostname)
            for tag in _auto_tags_for_hostname(hostname):
                await add_tag(host, tag)
        except Exception:
            pass

    await safe_edit_text(
        callback.message,
        f"Переклассификация завершена. Обновлено: <b>{updated}</b>",
        parse_mode="HTML",
        reply_markup=_menu_kb(),
    )


@router.callback_query(F.data.regexp(r"^net:excl:[0-9.]+$"))
async def callback_exclude(callback: CallbackQuery) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    await set_excluded(host, True)
    # Refresh host detail
    await callback_host_detail(callback)


@router.callback_query(F.data.regexp(r"^net:incl:[0-9.]+$"))
async def callback_include(callback: CallbackQuery) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    await set_excluded(host, False)
    # Refresh host detail
    await callback_host_detail(callback)


@router.callback_query(F.data.regexp(r"^net:host:[0-9.]+$"))
async def callback_host_detail(callback: CallbackQuery) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    row = await get_host(host)
    if not row:
        await callback.answer("Хост не найден.", show_alert=True)
        return

    _host, segment, excluded, first_seen, last_seen, hostname, ports, initial_segment = row

    seg_label = _segment_label_for_ip(host)
    if seg_label and seg_label != segment:
        await upsert_hosts([host], seg_label)
        segment = seg_label

    # Resolve hostname if missing
    if not hostname:
        try:
            hostname = socket.gethostbyaddr(host)[0]
            await update_hostname(host, hostname)
        except Exception:
            hostname = ""

    if hostname:
        for tag in _auto_tags_for_hostname(hostname):
            await add_tag(host, tag)

    status = "Исключён" if excluded else "Активен"
    lines = [
        f"<b>Хост</b>: <code>{_esc(host)}</code>",
        f"Статус: <b>{status}</b>",
        f"Сегмент: <b>{_esc(segment or '?')}</b>",
        f"Первичный сегмент: <b>{_esc(initial_segment or '?')}</b>",
        f"Первый раз: {datetime.fromtimestamp(first_seen).strftime('%Y-%m-%d %H:%M')}",
        f"Последний раз: {datetime.fromtimestamp(last_seen).strftime('%Y-%m-%d %H:%M')}",
    ]

    if hostname:
        lines.append(f"Hostname: <code>{_esc(hostname)}</code>")

    if ports:
        port_list = [p for p in ports.split(",") if p]
        known, unknown = _split_ports(port_list)
        if known:
            lines.append(f"Порты: <b>{_esc(', '.join(known))}</b>")
        if unknown:
            lines.append(f"⚠️ Подозрительные: <b>{_esc(', '.join(unknown))}</b>")

    tags = await list_tags(host)
    if tags:
        pretty_tags = [TAG_LABELS.get(t, t) for t in tags]
        lines.append(f"Теги: <b>{', '.join(pretty_tags)}</b>")

    enrich_meta = await get_enrich(host)
    if enrich_meta:
        ad_ok, glpi_ok, vc_ok, ts = enrich_meta
        marks = []
        if ad_ok:
            marks.append("AD")
        if glpi_ok:
            marks.append("GLPI")
        if vc_ok:
            marks.append("vCenter")
        source_text = ", ".join(marks) if marks else "нет"
        tstamp = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "-"
        lines.append(f"Источники: <b>{source_text}</b> (обновлено: {tstamp})")

    enrich = await _enrich_host_lines(host, hostname)
    if enrich:
        lines.append("")
        lines.extend(enrich)

    history = await list_port_history(host, limit=3)
    if history:
        lines.append("История портов:")
        for ports_snapshot, ts in history:
            t = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
            snapshot_list = [p for p in (ports_snapshot or "").split(",") if p]
            known, unknown = _split_ports(snapshot_list)
            line = f"  {t}: "
            if known:
                line += ", ".join(known)
            if unknown:
                if known:
                    line += " | "
                line += "⚠️ " + ", ".join(unknown)
            lines.append(line)

    excl_btn = (
        InlineKeyboardButton(text="✅ Вернуть", callback_data=f"net:incl:{host}")
        if excluded else InlineKeyboardButton(text="🚫 Исключить", callback_data=f"net:excl:{host}")
    )

    await safe_edit_text(
        callback.message,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📶 Пинг", callback_data=f"net:ping:{host}")],
            [InlineKeyboardButton(text="🔍 Скан портов", callback_data=f"net:hostscan:{host}")],
            [InlineKeyboardButton(text="🔄 DNS", callback_data=f"net:hostdns:{host}")],
            [InlineKeyboardButton(text="🏷️ Теги", callback_data=f"net:tags:{host}")],
            [excl_btn],
            [InlineKeyboardButton(text="← Назад", callback_data="net:hostsback")],
            [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^net:ping:[0-9.]+$"))
async def callback_host_ping(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    data = await state.get_data()
    mode = data.get("net_mode", DEFAULT_MODE)
    speed = data.get("net_speed", DEFAULT_SPEED)

    await safe_edit_text(callback.message, f"Проверяю <code>{_esc(host)}</code>...", parse_mode="HTML")  # type: ignore[union-attr]

    ok, raw, _ports, up_hosts = await run_scan(host, mode=mode, speed=speed, discovery_only=True)
    if not ok:
        await safe_edit_text(callback.message, f"Ошибка проверки: <b>{_esc(raw)}</b>", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return

    status = "Доступен ✅" if host in up_hosts else "Недоступен ❌"
    await safe_edit_text(callback.message, f"<b>{status}</b>", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:hostdns:[0-9.]+$"))
async def callback_host_dns(callback: CallbackQuery) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    try:
        hostname = socket.gethostbyaddr(host)[0]
        await update_hostname(host, hostname)
        for tag in _auto_tags_for_hostname(hostname):
            await add_tag(host, tag)
        msg = f"DNS: <code>{_esc(hostname)}</code>"
    except Exception:
        msg = "DNS не найден."
    await safe_edit_text(callback.message, msg, parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:hostscan:[0-9.]+$"))
async def callback_host_scan(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    data = await state.get_data()
    mode = data.get("net_mode", DEFAULT_MODE)
    speed = data.get("net_speed", DEFAULT_SPEED)

    await safe_edit_text(callback.message, f"Сканирую <code>{_esc(host)}</code>...", parse_mode="HTML")  # type: ignore[union-attr]

    ok, raw, open_ports, _up = await run_scan(host, mode=mode, speed=speed, discovery_only=False)
    if not ok:
        await safe_edit_text(callback.message, f"Ошибка скана: <b>{_esc(raw)}</b>", parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]
        return

    ports = open_ports.get(host, [])
    await update_ports(host, ports)

    summary = _scan_summary({host: ports})
    await safe_edit_text(callback.message, summary, parse_mode="HTML", reply_markup=_menu_kb())  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:tags:[0-9.]+$"))
async def callback_host_tags(callback: CallbackQuery) -> None:
    await callback.answer()
    host = (callback.data or "").split(":", 2)[2]
    tags = await list_tags(host)
    await safe_edit_text(callback.message, f"<b>Теги для {host}</b>", parse_mode="HTML", reply_markup=_tags_kb(host, tags))  # type: ignore[union-attr]


@router.callback_query(F.data.regexp(r"^net:tag:[0-9.]+:[a-z]+$"))
async def callback_toggle_tag(callback: CallbackQuery) -> None:
    await callback.answer()
    parts = (callback.data or "").split(":", 3)
    host = parts[2]
    tag = parts[3]
    await toggle_tag(host, tag)
    tags = await list_tags(host)
    await safe_edit_text(callback.message, f"<b>Теги для {host}</b>", parse_mode="HTML", reply_markup=_tags_kb(host, tags))  # type: ignore[union-attr]
