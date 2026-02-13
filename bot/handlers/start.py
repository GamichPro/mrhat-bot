"""
/start, /help, /domain, /menu command handlers.

Provides the central interactive menu with domain selection,
submenus for each feature area, and action dispatching.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import time
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    FSInputFile,
)

from config.settings import BASE_DIR, DOMAINS, settings
from bot.utils.cache import get_cache_stats
from bot.utils.helpers import _esc
from bot.utils.telegram import safe_edit_text
from bot.services.talk_service import get_random_line
from bot.services.bot_messages import get_recent_message_ids
from bot.handlers.glpi_kb import (
    DASHBOARD_CHAT_ID,
    DASHBOARD_THREAD_ID,
    GLPI_MENU_TEXT,
    build_glpi_menu_kb,
    get_glpi_topic_menu_message_id,
)

logger = logging.getLogger(__name__)

router = Router(name="start")

HELP_TEXT = (
    "<b>Мистер Шляпа - управление Active Directory</b>\n"
    "\n"
    "<b>Домен:</b>\n"
    "/domain - выбрать / сменить домен (по умолчанию: все)\n"
    "/ad - меню управления AD\n"
    "\n"
    "<b>Пользователи:</b>\n"
    "/userinfo, /ui &lt;логин&gt; - информация о пользователе\n"
    "/search, /s &lt;запрос&gt; - поиск по имени или логину\n"
    "/find &lt;запрос&gt; - поиск по пользователям, группам и GPO\n"
    "/allusers - список всех пользователей AD\n"
    "/adduser - создать пользователя (пошагово)\n"
    "/resetpw, /rp &lt;логин&gt; - сбросить пароль\n"
    "/disableuser, /dis &lt;логин&gt; - отключить учётную запись\n"
    "/enableuser, /en &lt;логин&gt; - включить учётную запись\n"
    "/unlockuser &lt;логин&gt; - разблокировать учётную запись\n"
    "/setdescription &lt;логин&gt; &lt;текст&gt; - изменить описание\n"
    "/favorites, /fav - избранные пользователи\n"
    "\n"
    "<b>Группы:</b>\n"
    "/groups, /g [запрос] - список групп безопасности\n"
    "/addtogroup &lt;логин&gt; &lt;группа&gt; - добавить в группу\n"
    "/removefromgroup &lt;логин&gt; &lt;группа&gt; - удалить из группы\n"
    "/groupmembers &lt;группа&gt; - участники группы\n"
    "/domainadmins [группа] - администраторы домена\n"
    "/sessions &lt;логин&gt; - активные сессии (ПК)\n"
    "\n"
    "<b>Серверы:</b>\n"
    "/servers - управление серверами\n"
    "/printers - принтеры и очереди\n"
    "/net - сеть (сканирование)\n"
    "\n"
    "<b>VMware vSphere:</b>\n"
    "/vms [запрос] - виртуальные машины\n"
    "\n"
    "<b>GLPI:</b>\n"
    "/glpi - заявки, проекты, база знаний\n"
    "/kb - быстрый доступ к базе знаний\n"
    "\n"
    "<b>Мистер Шляпа:</b>\n"
    "/talk - факты и цитаты с сарказмом\n"
    "\n"
    "<b>Групповые политики:</b>\n"
    "/gpolist - список всех GPO\n"
    "/gpoinfo &lt;имя&gt; - подробности о GPO\n"
    "\n"
    "/menu - главное меню\n"
    "/help - показать это меню\n"
    "\n"
    "<b>Администрирование бота:</b>\n"
    "/health - состояние бота\n"
    "/restart - перезапуск бота\n"
    "/cache_stats - статистика кэша\n"
    "/debug - экспорт логов (markdown)\n"
    "/purge [N] - удалить последние N сообщений (где возможно)\n"
    "\n"
    "<i>Также работает inline-поиск: @bot_username запрос</i>\n"
)


# ── FSM for menu-initiated searches ─────────────────────────────


class MenuSearchFSM(StatesGroup):
    waiting_user_search = State()
    waiting_kb_search = State()


# ── Menu builders ────────────────────────────────────────────────


def _domain_keyboard() -> InlineKeyboardMarkup:
    """Build inline keyboard with available domains."""
    buttons = [
        [InlineKeyboardButton(text="Все домены", callback_data="domain:all")],
        *[
            [InlineKeyboardButton(
                text=f"{cfg['label']} ({domain})",
                callback_data=f"domain:{domain}",
            )]
            for domain, cfg in DOMAINS.items()
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _domain_line(domain: str | None) -> str:
    if domain == "all":
        return "Домен: <b>Все домены</b>"
    if domain and domain in DOMAINS:
        label = DOMAINS[domain]["label"]
        return f"Домен: <b>{label}</b> (<code>{domain}</code>)"
    return "Домен: <i>не выбран</i>"


def _main_menu_text(domain: str | None) -> str:
    """Build main menu text with current domain info."""
    return (
        "<b>Мистер Шляпа - управление AD</b>\n"
        f"{_domain_line(domain)}"
    )


def _main_menu_kb() -> InlineKeyboardMarkup:
    """Build main menu inline keyboard."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🧰 GLPI", callback_data="glpi:admin_menu"),
        ],
        [
            InlineKeyboardButton(text="🛠️ Сисадминство", callback_data="menu:sysadmin"),
        ],
        [
            InlineKeyboardButton(text="🎩💬 Мистер Шляпа говорит", callback_data="menu:talk"),
        ],
        [
            InlineKeyboardButton(text="❓ Помощь", callback_data="menu:help"),
        ],
        [
            InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close"),
        ],
    ])


def _submenu_ad_text(domain: str | None) -> str:
    return (
        "<b>Сисадминство — AD</b>\n"
        f"{_domain_line(domain)}"
    )


def _submenu_ad_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Инфо о пользователе", callback_data="adcmd:userinfo"),
            InlineKeyboardButton(text="Поиск", callback_data="mact:search_user"),
        ],
        [
            InlineKeyboardButton(text="Все пользователи", callback_data="mact:allusers"),
            InlineKeyboardButton(text="Создать пользователя", callback_data="mact:adduser"),
        ],
        [
            InlineKeyboardButton(text="Сброс пароля", callback_data="adcmd:resetpw"),
            InlineKeyboardButton(text="Отключить", callback_data="adcmd:disableuser"),
        ],
        [
            InlineKeyboardButton(text="Включить", callback_data="adcmd:enableuser"),
            InlineKeyboardButton(text="Разблокировать", callback_data="adcmd:unlockuser"),
        ],
        [
            InlineKeyboardButton(text="Описание", callback_data="adcmd:setdescription"),
            InlineKeyboardButton(text="Сессии", callback_data="adcmd:sessions"),
        ],
        [
            InlineKeyboardButton(text="Список групп", callback_data="mact:groups"),
            InlineKeyboardButton(text="Админы домена", callback_data="mact:domainadmins"),
        ],
        [
            InlineKeyboardButton(text="В группу", callback_data="adcmd:addtogroup"),
            InlineKeyboardButton(text="Из группы", callback_data="adcmd:removefromgroup"),
        ],
        [
            InlineKeyboardButton(text="Участники группы", callback_data="adcmd:groupmembers"),
        ],
        [
            InlineKeyboardButton(text="GPO список", callback_data="mact:gpolist"),
            InlineKeyboardButton(text="GPO инфо", callback_data="adcmd:gpoinfo"),
        ],
        [
            InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin"),
        ],
        [
            InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close"),
        ],
    ])


def _submenu_sysadmin_text(domain: str | None) -> str:
    return (
        "<b>Сисадминство</b>\n"
        f"{_domain_line(domain)}"
    )


def _submenu_sysadmin_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🗂️ Управление AD", callback_data="menu:ad"),
        ],
        [
            InlineKeyboardButton(text="🖧 Управление серверами", callback_data="menu:servers"),
        ],
        [
            InlineKeyboardButton(text="🖨️ Принтеры", callback_data="menu:printers"),
        ],
        [
            InlineKeyboardButton(text="🌐 Сеть", callback_data="menu:network"),
        ],
        [
            InlineKeyboardButton(text="🖥️ VMware vSphere", callback_data="menu:vmware"),
        ],
        [
            InlineKeyboardButton(text="⚙️ Дополнительно", callback_data="menu:sysadmin_more"),
        ],
        [
            InlineKeyboardButton(text="🔁 Сменить домен", callback_data="menu:domain"),
        ],
        [
            InlineKeyboardButton(text="← Главное меню", callback_data="menu:main"),
        ],
        [
            InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close"),
        ],
    ])


def _submenu_sysadmin_more_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🌾 Tegridy Farms", callback_data="menu:tegridy"),
        ],
        [
            InlineKeyboardButton(text="❗️✖️ Перезапуск бота", callback_data="menu:restart"),
            InlineKeyboardButton(text="🧪 Debug логи", callback_data="menu:debug"),
        ],
        [
            InlineKeyboardButton(text="🧹 Purge сообщений", callback_data="menu:purge"),
        ],
        [
            InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin"),
        ],
        [
            InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close"),
        ],
    ])


def _submenu_vmware_text(domain: str | None) -> str:
    return (
        "<b>Сисадминство — VMware vSphere</b>\n"
        f"{_domain_line(domain)}"
    )


def _submenu_vmware_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Список ВМ", callback_data="mact:vms")],
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ])


def _submenu_kb_text() -> str:
    return "<b>База знаний GLPI</b>"


def _submenu_kb_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Все статьи", callback_data="mact:kb_all")],
        [InlineKeyboardButton(text="Поиск статей", callback_data="mact:kb_search")],
        [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ])


# ── /start ───────────────────────────────────────────────────────


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    """Public entrypoint: open GLPI menu immediately."""
    await state.clear()
    await message.answer(
        GLPI_MENU_TEXT,
        parse_mode="HTML",
        reply_markup=build_glpi_menu_kb(),
    )


# ── /menu ────────────────────────────────────────────────────────


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    """Owner entrypoint (kept for compatibility)."""
    user_id = message.from_user.id if message.from_user else 0
    if not settings.is_owner(user_id):
        await state.clear()
        await message.answer(
            GLPI_MENU_TEXT,
            parse_mode="HTML",
            reply_markup=build_glpi_menu_kb(),
        )
        return

    # Clear any active FSM state so menu works cleanly
    await state.set_state(None)

    data = await state.get_data()
    domain = data.get("domain")

    if not domain:
        domain = "all"
        await state.update_data(domain=domain)

    await message.answer(
        _main_menu_text(domain),
        parse_mode="HTML",
        reply_markup=_main_menu_kb(),
    )


# ── /admin ───────────────────────────────────────────────────────


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    """Open admin menu. OWNER only."""
    user_id = message.from_user.id if message.from_user else 0
    if not settings.is_owner(user_id):
        await state.clear()
        await message.answer(
            GLPI_MENU_TEXT,
            parse_mode="HTML",
            reply_markup=build_glpi_menu_kb(),
        )
        return

    await state.set_state(None)

    data = await state.get_data()
    domain = data.get("domain")

    if not domain:
        domain = "all"
        await state.update_data(domain=domain)

    await message.answer(
        _main_menu_text(domain),
        parse_mode="HTML",
        reply_markup=_main_menu_kb(),
    )


# ── /ad ──────────────────────────────────────────────────────────


@router.message(Command("ad"))
async def cmd_ad(message: Message, state: FSMContext) -> None:
    """Open AD submenu directly."""
    data = await state.get_data()
    domain = data.get("domain")

    if not domain:
        domain = "all"
        await state.update_data(domain=domain)

    await message.answer(
        _submenu_ad_text(domain),
        parse_mode="HTML",
        reply_markup=_submenu_ad_kb(),
    )


# ── /domain ──────────────────────────────────────────────────────


@router.message(Command("domain"))
async def cmd_domain(message: Message) -> None:
    """Show domain selection buttons."""
    await message.answer(
        "Выберите домен:",
        reply_markup=_domain_keyboard(),
    )


# ── /help ────────────────────────────────────────────────────────


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Show full command list."""
    await message.answer(HELP_TEXT, parse_mode="HTML")


# ── /cache_stats ────────────────────────────────────────────────


@router.message(Command("cache_stats"))
async def cmd_cache_stats(message: Message) -> None:
    """Show cache statistics."""
    stats = get_cache_stats()
    ttl = settings.redis.cache_ttl
    enabled = "да" if ttl > 0 else "нет"
    text = (
        "<b>Статистика кэша</b>\n"
        f"Включен: <b>{enabled}</b>\n"
        f"TTL (сек): <code>{ttl}</code>\n"
        f"Всего записей: <code>{stats['total_entries']}</code>\n"
        f"Активных: <code>{stats['active_entries']}</code>\n"
        f"Просроченных: <code>{stats['expired_entries']}</code>"
    )
    await message.answer(text, parse_mode="HTML")


# ── /restart ─────────────────────────────────────────────────────


@router.message(Command("restart"))
async def cmd_restart(message: Message) -> None:
    """Restart the bot process. Superadmin only."""
    user_id = message.from_user.id if message.from_user else 0
    if not settings.is_superadmin(user_id):
        await message.answer("Доступ запрещён. Только суперадмин может перезапустить бота.")
        return

    await message.answer("Бот перезапускается...")
    logger.info("Bot restart requested by user_id=%d", user_id)

    # Small delay to let the message send
    await asyncio.sleep(1)

    # Re-exec the current process
    os.execv(sys.executable, [sys.executable] + sys.argv)


# ── /health ─────────────────────────────────────────────────────


@router.message(Command("health"))
async def cmd_health(message: Message) -> None:
    """Show bot health status and uptime."""
    from bot.main import get_uptime
    from bot.utils.cache import get_cache_stats

    hours, minutes, seconds = get_uptime()

    # Get cache stats
    cache_stats = get_cache_stats()

    # Check AD connection (quick test)
    ad_status = "?"
    ad_error = ""
    try:
        from bot.services.ad_service import ADService
        ad = ADService()
        # Try a simple operation
        _, test_error = await ad.search_users("test", limit=1)
        ad_status = "OK" if test_error is None else "ERR"
        if test_error:
            ad_error = f" ({_esc(str(test_error))[:120]})"
    except Exception as exc:
        ad_status = "ERR"
        ad_error = f" ({_esc(str(exc))[:120]})"

    # Memory usage (if psutil available)
    memory_info = ""
    try:
        import psutil
        process = psutil.Process()
        memory_mb = process.memory_info().rss / 1024 / 1024
        memory_info = f"\nПамять: {memory_mb:.1f} MB"
    except ImportError:
        pass

    mode = "webhook" if settings.bot.webhook_url else "polling"
    storage = "redis" if settings.redis.url else "memory"
    db_ok = "OK" if settings.db.resolved_path.exists() else "ERR"

    # DB metrics
    db_metrics = ""
    try:
        import sqlite3
        from bot.services.network_inventory import DB_PATH as NET_DB

        def _db_info(path):
            if not path.exists():
                return None
            with sqlite3.connect(path) as conn:
                page_size = conn.execute("PRAGMA page_size").fetchone()[0]
                page_count = conn.execute("PRAGMA page_count").fetchone()[0]
                journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
            size_kb = (page_size * page_count) // 1024
            return f"{path.name}: {size_kb} KB, journal={journal}"

        audit_info = _db_info(settings.db.resolved_path)
        net_info = _db_info(NET_DB)
        parts = [p for p in (audit_info, net_info) if p]
        if parts:
            db_metrics = "\nDB: " + " | ".join(parts)
    except Exception:
        db_metrics = ""

    text = (
        "<b>Состояние бота</b>\n\n"
        f"Аптайм: {hours}ч {minutes}м {seconds}с\n"
        f"Режим: {mode}\n"
        f"Хранилище FSM: {storage}\n"
        f"БД: {db_ok}{db_metrics}\n"
        f"AD: {ad_status}{ad_error}{memory_info}\n"
        f"Кэш: {cache_stats['active_entries']} записей\n"
        f"Версия: 2.1.0"
    )

    await message.answer(text, parse_mode="HTML")


# ── /debug ──────────────────────────────────────────────────────


_REDACT_PATTERNS = [
    (re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"(?i)\b(token|password|secret|app[-_ ]?token|authorization)\b\s*[:=]\s*\S+"), r"\1=<REDACTED>"),
]


def _redact_line(line: str) -> str:
    """Redact secrets from log lines before export."""
    redacted = line
    for pattern, repl in _REDACT_PATTERNS:
        redacted = pattern.sub(repl, redacted)
    return redacted


def _export_logs_md(max_lines: int = 500) -> tuple[Path | None, int, str | None]:
    """Export bot logs to a markdown file. Returns (path, line_count, error)."""
    log_path = settings.log.resolved_file
    if not log_path.exists():
        return None, 0, "Файл логов не найден."

    try:
        with log_path.open("r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except OSError:
        return None, 0, "Не удалось прочитать файл логов."

    tail_lines = lines[-max_lines:] if len(lines) > max_lines else lines
    redacted_lines = [_redact_line(l.rstrip("\n")) for l in tail_lines]

    timestamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    out_dir = Path(BASE_DIR) / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"bot_logs_{timestamp}.md"

    md = ["# Bot Logs", "", f"Source: {log_path}", "", "```", *redacted_lines, "```", ""]

    try:
        out_path.write_text("\n".join(md), encoding="utf-8")
    except OSError:
        return None, 0, "Не удалось записать экспорт логов."

    return out_path, len(tail_lines), None


@router.message(Command("debug"))
async def cmd_debug(message: Message) -> None:
    """Export bot logs to a markdown file and send it."""
    user_id = message.from_user.id if message.from_user else 0
    if not settings.is_superadmin(user_id):
        await message.answer("Доступ запрещён. Только суперадмин может выгружать логи.")
        return

    out_path, line_count, error = _export_logs_md()
    if error or out_path is None:
        await message.answer(error or "Ошибка экспорта логов.")
        return

    await message.answer_document(
        FSInputFile(str(out_path)),
        caption=f"Логи бота (последние {line_count} строк)",
    )


@router.callback_query(F.data == "menu:debug")
async def callback_menu_debug(callback: CallbackQuery) -> None:
    """Export bot logs from the menu (superadmin only)."""
    await callback.answer()
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer(
            "Доступ запрещён. Только суперадмин может выгружать логи.",
            show_alert=True,
        )
        return

    out_path, line_count, error = _export_logs_md()
    if error or out_path is None:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            error or "Ошибка экспорта логов.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
            ]),
        )
        return

    await callback.message.answer_document(  # type: ignore[union-attr]
        FSInputFile(str(out_path)),
        caption=f"Логи бота (последние {line_count} строк)",
    )


# ── /purge ─────────────────────────────────────────────────────


def _clamp_purge_count(raw: int | None) -> int:
    if raw is None:
        return 500
    return max(1, min(int(raw), 500))


async def _purge_messages(bot, chat_id: int, message_ids: list[int]) -> tuple[int, int]:
    """Delete only bot-sent messages by recorded message IDs."""
    deleted = 0
    failed = 0
    for mid in message_ids:
        try:
            await bot.delete_message(chat_id, mid)
            deleted += 1
        except Exception:
            failed += 1
    return deleted, failed


@router.message(Command("purge"))
async def cmd_purge(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Ask confirmation to purge last N messages in current chat."""
    raw = None
    if command.args:
        try:
            raw = int(command.args.strip())
        except ValueError:
            raw = None
    count = _clamp_purge_count(raw)
    await state.update_data(purge_count=count)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"Да, удалить {count}", callback_data="menu:purge_ok"),
            InlineKeyboardButton(text="Отмена", callback_data="menu:sysadmin"),
        ],
    ])

    await message.answer(
        f"Удалить последние <b>{count}</b> сообщений <b>бота</b> в этом чате?\n"
        "<i>Удаляются только сообщения бота, которые он помнит.</i>",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "menu:purge")
async def callback_menu_purge(callback: CallbackQuery, state: FSMContext) -> None:
    """Show purge confirmation from menu."""
    await callback.answer()
    count = _clamp_purge_count((await state.get_data()).get("purge_count"))
    await state.update_data(purge_count=count)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"Да, удалить {count}", callback_data="menu:purge_ok"),
            InlineKeyboardButton(text="Отмена", callback_data="menu:sysadmin"),
        ],
    ])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Удалить последние <b>{count}</b> сообщений <b>бота</b> в этом чате?\n"
        "<i>Удаляются только сообщения бота, которые он помнит.</i>",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "menu:purge_ok")
async def callback_menu_purge_ok(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute purge."""
    await callback.answer()
    data = await state.get_data()
    count = _clamp_purge_count(data.get("purge_count"))

    if not callback.message:
        return

    chat_id = callback.message.chat.id
    message_ids = await get_recent_message_ids(chat_id, limit=count)

    deleted, failed = await _purge_messages(callback.bot, chat_id, message_ids)

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Готово. Удалено: <b>{deleted}</b> | Не удалось: <b>{failed}</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
        ]),
    )


# ── Domain selection callback ────────────────────────────────────


@router.callback_query(F.data.startswith("domain:"))
async def callback_domain_select(callback: CallbackQuery, state: FSMContext) -> None:
    """Save selected domain to FSM state, then show main menu."""
    domain = (callback.data or "").split(":", 1)[1]
    if domain != "all" and domain not in DOMAINS:
        await callback.answer("Неизвестный домен.", show_alert=True)
        return

    await state.update_data(domain=domain)
    await callback.answer()

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _main_menu_text(domain),
        parse_mode="HTML",
        reply_markup=_main_menu_kb(),
    )


# ── Main menu callback ──────────────────────────────────────────


@router.callback_query(F.data == "menu:main")
async def callback_main_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """Return to the main menu."""
    # Clear any active FSM state
    await state.set_state(None)
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _main_menu_text(domain),
        parse_mode="HTML",
        reply_markup=_main_menu_kb(),
    )


# ── Close menu callback ──────────────────────────────────────────


@router.callback_query(F.data == "menu:close")
async def callback_menu_close(callback: CallbackQuery) -> None:
    """Delete the menu message."""
    await callback.answer()

    # Dashboard is pinned and must not be removed.
    msg = callback.message
    if msg is not None and msg.chat.id == DASHBOARD_CHAT_ID:
        if getattr(msg, "message_thread_id", None) == DASHBOARD_THREAD_ID:
            pinned_mid = await get_glpi_topic_menu_message_id()
            if pinned_mid and msg.message_id == pinned_mid:
                # Silently ignore.
                return

    await callback.message.delete()  # type: ignore[union-attr]


# ── Submenu callbacks ────────────────────────────────────────────


@router.callback_query(F.data == "menu:sysadmin")
async def callback_menu_sysadmin(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _submenu_sysadmin_text(domain),
        parse_mode="HTML",
        reply_markup=_submenu_sysadmin_kb(),
    )


@router.callback_query(F.data == "menu:sysadmin_more")
async def callback_menu_sysadmin_more(callback: CallbackQuery) -> None:
    await callback.answer()
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>⚙️ Сисадминство — Дополнительно</b>",
        parse_mode="HTML",
        reply_markup=_submenu_sysadmin_more_kb(),
    )


@router.callback_query(F.data == "menu:ad")
async def callback_menu_ad(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _submenu_ad_text(domain),
        parse_mode="HTML",
        reply_markup=_submenu_ad_kb(),
    )


@router.callback_query(F.data == "menu:servers")
async def callback_menu_servers(callback: CallbackQuery, state: FSMContext) -> None:
    """Show servers list from main menu button."""
    await mact_servers(callback, state)


@router.callback_query(F.data == "menu:vmware")
async def callback_menu_vmware(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain") or "all"

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _submenu_vmware_text(domain),
        parse_mode="HTML",
        reply_markup=_submenu_vmware_kb(),
    )



@router.callback_query(F.data == "menu:talk")
async def callback_menu_talk(callback: CallbackQuery) -> None:
    await callback.answer()
    line = get_random_line()

    channel_id = settings.bot.tegridy_farms_channel_id
    if channel_id and channel_id != 0:
        if callback.message and callback.message.chat.id != channel_id:  # type: ignore[union-attr]
            await callback.bot.send_message(channel_id, line)

    text = f"<b>🎩 Мистер Шляпа:</b>\n{_esc(line)}"
    if channel_id and channel_id != 0:
        text += "\n\n<i>Отправлено в канал</i>"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Еще", callback_data="menu:talk")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu:main")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "menu:restart")
async def callback_menu_restart(callback: CallbackQuery) -> None:
    """Ask for confirmation before restarting the bot."""
    await callback.answer()
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer(
            "Доступ запрещён. Только суперадмин может перезапустить бота.",
            show_alert=True,
        )
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Да, перезапустить", callback_data="menu:restart_ok"),
            InlineKeyboardButton(text="Отмена", callback_data="menu:main"),
        ],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>Перезапуск бота</b>\n\nПодтвердите действие:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "menu:restart_ok")
async def callback_menu_restart_ok(callback: CallbackQuery) -> None:
    """Restart the bot process. Superadmin only."""
    await callback.answer()
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer(
            "Доступ запрещён. Только суперадмин может перезапустить бота.",
            show_alert=True,
        )
        return

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "Бот перезапускается...",
        parse_mode="HTML",
    )
    logger.info("Bot restart requested by user_id=%d", user_id)

    # Small delay to let the message send
    await asyncio.sleep(1)

    # Re-exec the current process
    os.execv(sys.executable, [sys.executable] + sys.argv)


@router.callback_query(F.data == "menu:tegridy")
async def callback_menu_tegridy(callback: CallbackQuery, state: FSMContext) -> None:
    """Show Tegridy Farms submenu, then immediately load statuses."""
    await callback.answer()

    # Redirect to the tegridy farms status handler
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Загрузить статусы", callback_data="mact:tegridy")],
        [InlineKeyboardButton(text="<< Главное меню", callback_data="menu:main")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>Tegridy Farms</b>\n\nУправление ботами на сервере.",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "menu:domain")
async def callback_menu_domain(callback: CallbackQuery, state: FSMContext) -> None:
    """Show domain selection from menu."""
    await callback.answer()
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "Выберите домен:",
        reply_markup=_domain_keyboard(),
    )


@router.callback_query(F.data == "menu:help")
async def callback_menu_help(callback: CallbackQuery, state: FSMContext) -> None:
    """Show help text with back button."""
    await callback.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        HELP_TEXT,
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── Menu actions (mact:*) ───────────────────────────────────────


_AD_CMD_HINTS: dict[str, str] = {
    "userinfo": "<code>/userinfo &lt;логин&gt;</code>",
    "resetpw": "<code>/resetpw &lt;логин&gt;</code>",
    "disableuser": "<code>/disableuser &lt;логин&gt;</code>",
    "enableuser": "<code>/enableuser &lt;логин&gt;</code>",
    "unlockuser": "<code>/unlockuser &lt;логин&gt;</code>",
    "setdescription": "<code>/setdescription &lt;логин&gt; &lt;текст&gt;</code>",
    "addtogroup": "<code>/addtogroup &lt;логин&gt; &lt;группа&gt;</code>",
    "removefromgroup": "<code>/removefromgroup &lt;логин&gt; &lt;группа&gt;</code>",
    "groupmembers": "<code>/groupmembers &lt;группа&gt;</code>",
    "sessions": "<code>/sessions &lt;логин&gt;</code>",
    "gpoinfo": "<code>/gpoinfo &lt;имя&gt;</code>",
}


@router.callback_query(F.data.startswith("adcmd:"))
async def callback_ad_command_hint(callback: CallbackQuery) -> None:
    """Show a short hint for AD command usage."""
    await callback.answer()
    cmd = (callback.data or "").split(":", 1)[1]
    hint = _AD_CMD_HINTS.get(cmd)
    if not hint:
        await callback.answer("Команда не найдена.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Введите команду:\n{hint}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "mact:search_user")
async def mact_search_user(callback: CallbackQuery, state: FSMContext) -> None:
    """Start user search FSM from menu."""
    await callback.answer()
    await state.set_state(MenuSearchFSM.waiting_user_search)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Отмена", callback_data="menu:ad")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "Введите имя или логин для поиска:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "mact:allusers")
async def mact_allusers(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /allusers logic from menu."""
    from bot.services.ad_service import ADService
    from bot.utils.helpers import _esc, format_operation_error

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Сначала выберите домен.",
            reply_markup=_domain_keyboard(),
        )
        return

    await safe_edit_text(callback.message, "Загрузка пользователей...")  # type: ignore[union-attr]

    ad = ADService()
    result, error = await ad.get_all_users(limit=500, server=domain)
    if error or result is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("список пользователей", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if result.count == 0:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Пользователи не найдены.",
            reply_markup=kb,
        )
        return

    # Format first page
    PAGE_SIZE = 10
    total = result.count
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page_users = result.users[:PAGE_SIZE]

    lines = [f"<b>Все пользователи AD ({total}, стр. 1/{total_pages}):</b>", ""]
    for i, user in enumerate(page_users, 1):
        status = "+" if user.enabled else "-"
        name = user.name or "N/A"
        sam = user.sam_account_name or "N/A"
        lines.append(f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}")

    rows: list[list[InlineKeyboardButton]] = []
    if total_pages > 1:
        rows.append([InlineKeyboardButton(text="Вперёд >", callback_data="allusr:1")])
    rows.append([InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")])
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data == "mact:adduser")
async def mact_adduser(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /adduser FSM from menu. Send a synthetic /adduser message."""
    await callback.answer()
    # We can't easily re-trigger a command handler, so inform user to type it
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "Для создания пользователя введите команду:\n"
        "<code>/adduser</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "mact:domainadmins")
async def mact_domainadmins(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /domainadmins logic from menu."""
    from bot.services.ad_service import ADService
    from bot.utils.helpers import _esc, format_domain_admins, format_operation_error

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Сначала выберите домен.",
            reply_markup=_domain_keyboard(),
        )
        return

    await safe_edit_text(callback.message, "Загрузка администраторов домена...")  # type: ignore[union-attr]

    ad = ADService()
    group_name = "Администраторы домена"
    result, error = await ad.get_domain_admins(group_name=group_name, server=domain)
    if error or result is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("администраторы домена", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if result.count == 0:
        text = f"Нет участников в <b>{_esc(group_name)}</b>."
    else:
        text = format_domain_admins(result.users, group_name)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "mact:groups")
async def mact_groups(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /groups logic from menu."""
    from bot.services.ad_service import ADService
    from bot.utils.helpers import _esc, format_operation_error

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Сначала выберите домен.",
            reply_markup=_domain_keyboard(),
        )
        return

    await safe_edit_text(callback.message, "Загрузка групп...")  # type: ignore[union-attr]

    ad = ADService()
    result, error = await ad.search_groups(query="", server=domain)
    if error or result is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("поиск групп", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if result.count == 0:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Группы не найдены.",
            reply_markup=kb,
        )
        return

    # Import group list builder from group_management
    from bot.handlers.group_management import (
        _build_group_list_kb,
        _build_group_list_text,
        _cache_groups,
    )

    await _cache_groups(state, result)
    await state.update_data(groups_result=[g.model_dump() for g in result.groups], groups_query="")

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_group_list_text(result, page=0),
        parse_mode="HTML",
        reply_markup=_build_group_list_kb(result, page=0),
    )


@router.callback_query(F.data == "mact:servers")
async def mact_servers(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /servers logic from menu."""
    from bot.services.ad_service import ADService
    from bot.utils.helpers import format_operation_error

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Сначала выберите домен.",
            reply_markup=_domain_keyboard(),
        )
        return
    if domain == "all":
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Для списка серверов нужен конкретный домен. Выберите домен:",
            reply_markup=_domain_keyboard(),
        )
        return

    await safe_edit_text(callback.message, f"Загрузка серверов {domain}...")  # type: ignore[union-attr]

    ad = ADService()
    result_data, error = await ad.get_servers(server=domain)
    if error or result_data is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("список серверов", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    servers = result_data.get("Servers", [])
    if not servers:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Серверы не найдены.",
            reply_markup=kb,
        )
        return

    from bot.handlers.server_management import _build_servers_kb, _build_servers_text, _srv_hash

    cache: dict[str, str] = {}
    for s in servers:
        name = s.get("Name", "")
        if name:
            cache[_srv_hash(name)] = name
    await state.update_data(servers_cache=cache, servers_data=servers)

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_servers_text(servers, page=0, domain=domain),
        parse_mode="HTML",
        reply_markup=_build_servers_kb(servers, page=0),
    )


@router.callback_query(F.data == "mact:gpolist")
async def mact_gpolist(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /gpolist logic from menu."""
    from bot.services.ad_service import ADService
    from bot.utils.helpers import format_gpo_list, format_operation_error

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Сначала выберите домен.",
            reply_markup=_domain_keyboard(),
        )
        return

    await safe_edit_text(callback.message, "Загрузка списка GPO...")  # type: ignore[union-attr]

    ad = ADService()
    result, error = await ad.get_gpo_list(server=domain)
    if error or result is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("список GPO", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    text = format_gpo_list(result)
    if len(text) > 3900:
        text = text[:3900] + "\n..."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        [InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "mact:vms")
async def mact_vms(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /vms datacenter navigation from menu."""
    from bot.services.ad_service import ADService
    from bot.utils.helpers import _esc, format_operation_error
    from bot.handlers.vmware_management import _h, _show_dc_hosts

    await callback.answer()

    await safe_edit_text(callback.message, "Подключение к vCenter...")  # type: ignore[union-attr]

    ad = ADService()
    dcs, error = await ad.get_datacenters()
    if error or dcs is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← VMware", callback_data="menu:vmware")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("vCenter", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if not dcs:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← VMware", callback_data="menu:vmware")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Датацентры не найдены.",
            reply_markup=kb,
        )
        return

    # Single DC — go straight to hosts
    if len(dcs) == 1:
        dc_name = dcs[0]["Name"]
        await state.update_data(vc_dc=dc_name)
        await _show_dc_hosts(callback.message, state, dc_name, edit=True)  # type: ignore[arg-type]
        return

    # Multiple DCs — show selection
    cache = {_h(dc["Name"]): dc["Name"] for dc in dcs}
    await state.update_data(dc_cache=cache)

    rows: list[list[InlineKeyboardButton]] = []
    for dc in dcs:
        rows.append([
            InlineKeyboardButton(text=dc["Name"], callback_data=f"vcdc:{_h(dc['Name'])}"),
        ])
    rows.append([InlineKeyboardButton(text="← VMware", callback_data="menu:vmware")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>vCenter: Датацентры ({len(dcs)})</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data == "mact:kb_all")
async def mact_kb_all(callback: CallbackQuery, state: FSMContext) -> None:
    """Trigger /kb (all articles) from menu."""
    from bot.services.glpi_service import GLPIService
    from bot.utils.helpers import format_operation_error

    await callback.answer()

    await safe_edit_text(callback.message, "Загрузка базы знаний...")  # type: ignore[union-attr]

    glpi = GLPIService()
    articles, error = await glpi.search_kb(query="", limit=50)
    if error or articles is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← База знаний", callback_data="glpi:menu")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("база знаний", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if not articles:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← База знаний", callback_data="glpi:menu")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Статьи не найдены.",
            reply_markup=kb,
        )
        return

    from bot.handlers.glpi_kb import _build_articles_kb, _build_articles_text, _cache_articles

    await _cache_articles(state, articles)
    await state.update_data(kb_query="")

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_articles_text(articles, page=0),
        parse_mode="HTML",
        reply_markup=_build_articles_kb(articles, page=0),
    )


@router.callback_query(F.data == "mact:kb_search")
async def mact_kb_search(callback: CallbackQuery, state: FSMContext) -> None:
    """Start KB search FSM from menu."""
    await callback.answer()
    await state.set_state(MenuSearchFSM.waiting_kb_search)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Отмена", callback_data="glpi:menu")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        "Введите поисковый запрос для базы знаний:",
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── FSM handlers for menu-initiated searches ────────────────────


@router.message(MenuSearchFSM.waiting_user_search)
async def fsm_menu_user_search(message: Message, state: FSMContext) -> None:
    """Handle user search text from menu FSM."""
    query = (message.text or "").strip()

    if query.startswith("/"):
        if query.lower() == "/cancel":
            await state.set_state(None)
            await message.answer("Поиск отменён.")
        return

    if len(query) < 2:
        await message.answer("Запрос должен содержать минимум 2 символа. Попробуйте ещё раз.")
        return

    await state.set_state(None)

    from bot.services.ad_service import ADService
    from bot.utils.helpers import _esc, format_operation_error

    data = await state.get_data()
    domain = data.get("domain")
    if not domain:
        await message.answer("Сначала выберите домен: /domain")
        return

    wait_msg = await message.answer("Поиск...")

    ad = ADService()
    result, error = await ad.search_users(query, server=domain)

    if error:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(wait_msg, 
            format_operation_error("search", error),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    assert result is not None
    if result.count == 0:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Искать ещё", callback_data="mact:search_user")],
            [InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")],
        ])
        await safe_edit_text(wait_msg, 
            "Пользователи не найдены.",
            reply_markup=kb,
        )
        return

    # Format results using search module's formatter
    from bot.handlers.search import _build_pagination_keyboard, _format_search_page

    text = _format_search_page(result.users, 0, result.count, query)
    keyboard = _build_pagination_keyboard(query, 0, result.count)

    # Build combined keyboard with search pagination + menu back
    rows: list[list[InlineKeyboardButton]] = []
    if keyboard:
        rows.extend(keyboard.inline_keyboard)
    rows.append([InlineKeyboardButton(text="Искать ещё", callback_data="mact:search_user")])
    rows.append([InlineKeyboardButton(text="← Управление AD", callback_data="menu:ad")])

    await safe_edit_text(wait_msg, 
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(MenuSearchFSM.waiting_kb_search)
async def fsm_menu_kb_search(message: Message, state: FSMContext) -> None:
    """Handle KB search text from menu FSM."""
    query = (message.text or "").strip()

    if query.startswith("/"):
        if query.lower() == "/cancel":
            await state.set_state(None)
            await message.answer("Поиск отменён.")
        return

    if len(query) < 2:
        await message.answer("Запрос должен содержать минимум 2 символа. Попробуйте ещё раз.")
        return

    await state.set_state(None)

    from bot.services.glpi_service import GLPIService
    from bot.utils.helpers import _esc, format_operation_error

    wait_msg = await message.answer("Поиск в базе знаний...")

    glpi = GLPIService()
    articles, error = await glpi.search_kb(query=query, limit=50)

    if error or articles is None:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← База знаний", callback_data="glpi:menu")],
        ])
        await safe_edit_text(wait_msg, 
            format_operation_error("база знаний", error or "Неизвестная ошибка"),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    if not articles:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Искать ещё", callback_data="mact:kb_search")],
            [InlineKeyboardButton(text="← База знаний", callback_data="glpi:menu")],
        ])
        await safe_edit_text(wait_msg, 
            f"Статьи по запросу '{_esc(query)}' не найдены.",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    from bot.handlers.glpi_kb import _build_articles_kb, _build_articles_text, _cache_articles

    await _cache_articles(state, articles)
    await state.update_data(kb_query=query)

    await safe_edit_text(wait_msg, 
        _build_articles_text(articles, page=0, query=query),
        parse_mode="HTML",
        reply_markup=_build_articles_kb(articles, page=0, query=query),
    )
