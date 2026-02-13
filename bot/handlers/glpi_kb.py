"""
GLPI handler: /glpi — tickets, projects, and knowledge base management.

Navigation: Main menu -> Section -> List/Create/Edit.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from math import ceil
from typing import Any
from datetime import datetime, timezone

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.exceptions import TelegramBadRequest

from bot.services.glpi_service import GLPIService
from bot.services.audit_log import log_user_action
from bot.services.audit_notifier import notify_admin_action
from config.settings import settings
from bot.services.glpi_assignments import (
    store,
    announce_assignment,
    broadcast_new_ticket,
    notify_assignee_dm,
    schedule_reminder,
    schedule_reminder_dm,
    cancel_reminder,
    cancel_reminder_dm,
    announce_comment,
    announce_status,
    announce_accept,
    format_actor,
    get_ticket_history,
    record_history,
    persist_assignment,
    clear_assignment,
    resolve_assignee,
    get_assignee_user_id,
    get_default_reminder,
    set_default_reminder,
    get_solve_template,
    set_solve_template,
    add_watcher,
    remove_watcher,
    is_watching,
    notify_watchers,
    remove_all_watchers,
    CHARACTER_HANDLES,
    CHARACTER_USER_IDS,
)
from bot.utils.helpers import _esc, format_operation_error

router = Router(name="glpi")

logger = logging.getLogger(__name__)
glpi = GLPIService()

ITEMS_PER_PAGE = 6


@router.message(F.chat.id == DASHBOARD_CHAT_ID, F.message_thread_id == DASHBOARD_THREAD_ID)
async def topic_glpi_entrypoint(message: Message, state: FSMContext) -> None:
    """Group discussion entrypoint.

    Any message in the allowed topic refreshes/pins the GLPI menu.
    We try to delete command messages to keep the topic clean.
    """
    await state.clear()
    try:
        await ensure_pinned_dashboard(message.bot)
    except Exception:
        logger.exception("Failed to ensure GLPI topic menu")

    text = (message.text or "").strip()
    if text.startswith("/"):
        try:
            await message.delete()
        except Exception:
            pass


def _parse_glpi_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        # GLPI often returns "YYYY-MM-DD HH:MM:SS" without timezone
        if "T" not in text and len(text) == 19:
            return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return None


def _format_age(created: datetime | None) -> str:
    if not created:
        return "N/A"

    if created.tzinfo is None:
        now = datetime.now()
    else:
        now = datetime.now(timezone.utc)

    delta = now - created
    days = delta.days
    hours = delta.seconds // 3600
    mins = (delta.seconds % 3600) // 60
    return f"{days}д {hours}ч {mins}м"


# ═══════════════════════════════════════════════════════════════════
#  FSM States
# ═══════════════════════════════════════════════════════════════════


class TicketCreateFSM(StatesGroup):
    """FSM for ticket creation."""
    waiting_for_name = State()
    waiting_for_content = State()
    waiting_for_priority = State()


class TicketExpressFSM(StatesGroup):
    """FSM for express ticket creation (name only)."""
    waiting_for_name = State()


class TicketEditFSM(StatesGroup):
    """FSM for ticket editing."""
    waiting_for_field = State()
    waiting_for_value = State()


class TicketFollowupFSM(StatesGroup):
    """FSM for adding ticket followup."""
    waiting_for_content = State()


class TicketSolveFSM(StatesGroup):
    """FSM for solving/closing a ticket."""
    waiting_for_solution = State()


class ProjectCreateFSM(StatesGroup):
    """FSM for project creation."""
    waiting_for_name = State()
    waiting_for_content = State()


class ProjectEditFSM(StatesGroup):
    """FSM for project editing."""
    waiting_for_field = State()
    waiting_for_value = State()


class KBCreateFSM(StatesGroup):
    """FSM for KB article creation."""
    waiting_for_name = State()
    waiting_for_content = State()


class KBEditFSM(StatesGroup):
    """FSM for KB article editing."""
    waiting_for_field = State()
    waiting_for_value = State()


# ═══════════════════════════════════════════════════════════════════
#  Helpers
# ═══════════════════════════════════════════════════════════════════


def _hash8(item_id: int | str) -> str:
    return hashlib.md5(str(item_id).encode()).hexdigest()[:8]


def _strip_html(html: str) -> str:
    """Strip HTML tags for Telegram display."""
    text = re.sub(r'<br\s*/?>', '\n', html, flags=re.IGNORECASE)
    text = re.sub(r'<p[^>]*>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'</p>', '', text, flags=re.IGNORECASE)
    text = re.sub(r'<li[^>]*>', '\n  - ', text, flags=re.IGNORECASE)
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'&amp;', '&', text)
    text = re.sub(r'&lt;', '<', text)
    text = re.sub(r'&gt;', '>', text)
    text = re.sub(r'&quot;', '"', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _is_not_modified_error(exc: TelegramBadRequest) -> bool:
    return "message is not modified" in str(exc).lower()


async def _safe_edit_text(message: Message, *args: Any, **kwargs: Any) -> None:
    try:
        await message.edit_text(*args, **kwargs)
    except TelegramBadRequest as exc:
        if not _is_not_modified_error(exc):
            raise


TICKET_STATUS = {
    1: "Новая",
    2: "В работе",
    3: "Запланирована",
    4: "Ожидание",
    5: "Решена",
    6: "Закрыта",
}

TICKET_STATUS_ICON = {
    1: "\U0001f195", 2: "\U0001f527", 3: "\U0001f4c5", 4: "\u23f3", 5: "\u2705", 6: "\U0001f512",
}

PRIORITY_NAMES = {
    1: "Очень низкий",
    2: "Низкий",
    3: "Средний",
    4: "Высокий",
    5: "Очень высокий",
    6: "Критический",
}

PRIORITY_ICON = {
    1: "\u26aa", 2: "\U0001f7e2", 3: "\U0001f7e1", 4: "\U0001f7e0", 5: "\U0001f534", 6: "\U0001f534",
}


async def _cache_items(state: FSMContext, items: list, prefix: str) -> None:
    """Cache item id -> hash mapping."""
    data = await state.get_data()
    cache: dict[str, int] = data.get(f"{prefix}_cache", {})
    for item in items:
        item_id = item.get("id", 0)
        cache[_hash8(item_id)] = item_id
    await state.update_data(**{f"{prefix}_cache": cache, f"{prefix}_items": items})


def _with_main_menu(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    """Attach close button to any inline keyboard rows."""
    rows.append([InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ═══════════════════════════════════════════════════════════════════
#  Main Menu
# ═══════════════════════════════════════════════════════════════════


def build_glpi_menu_kb() -> InlineKeyboardMarkup:
    """Public builder for the GLPI main menu keyboard (tickets only)."""
    rows = [
        [
            InlineKeyboardButton(text="Заявки", callback_data="glpi:tickets"),
        ],
        [
            InlineKeyboardButton(text="Напоминания по умолчанию", callback_data="glpi:remdef"),
        ],
        [
            InlineKeyboardButton(text="Шаблон решения", callback_data="glpi:tpl"),
        ],
    ]
    return _with_main_menu(rows)


def build_glpi_menu_kb_topic() -> InlineKeyboardMarkup:
    """GLPI menu keyboard for the group topic (no close/delete button)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Заявки", callback_data="glpi:tickets")],
        [InlineKeyboardButton(text="Напоминания по умолчанию", callback_data="glpi:remdef")],
        [InlineKeyboardButton(text="Шаблон решения", callback_data="glpi:tpl")],
    ])


def build_glpi_admin_menu_kb() -> InlineKeyboardMarkup:
    """OWNER-only GLPI menu (tickets + projects + knowledge base)."""
    rows = [
        [
            InlineKeyboardButton(text="Заявки", callback_data="glpi:tickets"),
            InlineKeyboardButton(text="Проекты", callback_data="glpi:projects"),
        ],
        [
            InlineKeyboardButton(text="База знаний", callback_data="glpi:kb"),
        ],
        [
            InlineKeyboardButton(text="Напоминания по умолчанию", callback_data="glpi:remdef"),
        ],
        [
            InlineKeyboardButton(text="← /admin", callback_data="menu:main"),
        ],
    ]
    return _with_main_menu(rows)


GLPI_MENU_TEXT = (
    "<b>GLPI — Заявки</b>\n\n"
    "Откройте раздел:\n\n"
    "<i>💡 Быстрые команды:\n"
    "  /new Текст — мгновенная заявка + оповещение всех\n"
    "  ⚡ Экспресс-заявка — название → выбор исполнителя</i>"
)

GLPI_ADMIN_MENU_TEXT = (
    "<b>GLPI — Админ-меню</b>\n\n"
    "Выберите раздел:\n\n"
    "<i>💡 Быстрые команды:\n"
    "  /new Текст — мгновенная заявка + оповещение всех\n"
    "  ⚡ Экспресс-заявка — название → выбор исполнителя</i>"
)


def _greet_user_text(user: Any) -> str:
    """Resolve a friendly in-universe name for greetings."""
    try:
        name = resolve_assignee(getattr(user, "username", None), getattr(user, "full_name", None))
    except Exception:
        name = getattr(user, "full_name", None) or ""
    name = (name or "").strip() or "друг"
    return f"Привет, <b>{_esc(name)}</b>!\n\n"


@router.message(Command("glpi"))
async def cmd_glpi(message: Message, command: CommandObject, state: FSMContext) -> None:
    """GLPI main menu (public)."""
    await state.clear()
    greet = _greet_user_text(message.from_user)
    await message.answer(
        greet + GLPI_MENU_TEXT,
        parse_mode="HTML",
        reply_markup=build_glpi_menu_kb(),
    )


@router.callback_query(F.data == "glpi:menu")
async def callback_glpi_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.clear()
    greet = _greet_user_text(callback.from_user)
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        greet + GLPI_MENU_TEXT,
        parse_mode="HTML",
        reply_markup=build_glpi_menu_kb(),
    )


@router.callback_query(F.data == "glpi:admin_menu")
async def callback_glpi_admin_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()

    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_owner(user_id):
        await state.clear()
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            GLPI_MENU_TEXT,
            parse_mode="HTML",
            reply_markup=build_glpi_menu_kb(),
        )
        return

    await state.clear()
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        GLPI_ADMIN_MENU_TEXT,
        parse_mode="HTML",
        reply_markup=build_glpi_admin_menu_kb(),
    )


@router.callback_query(F.data == "glpi:remdef")
async def callback_glpi_default_reminders(callback: CallbackQuery) -> None:
    await callback.answer()
    enabled, hours = await get_default_reminder()
    status = "включены" if enabled else "выключены"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="2ч", callback_data="glpi:remdef:2h"),
            InlineKeyboardButton(text="6ч", callback_data="glpi:remdef:6h"),
            InlineKeyboardButton(text="24ч", callback_data="glpi:remdef:24h"),
        ],
        [
            InlineKeyboardButton(text="🚫 Не напоминать", callback_data="glpi:remdef:off"),
        ],
        [
            InlineKeyboardButton(text="← Назад", callback_data="glpi:menu"),
        ],
    ])

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"<b>Напоминания по умолчанию</b>\n\n"
        f"Сейчас: <b>{status}</b>\n"
        f"Интервал: <b>{hours} ч</b>",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^glpi:remdef:(2h|6h|24h|off)$"))
async def callback_glpi_default_reminders_set(callback: CallbackQuery) -> None:
    key = (callback.data or "").split(":")[2]
    await callback.answer()

    if key == "off":
        await set_default_reminder(False, 6)
        msg = "Напоминания по умолчанию выключены."
    else:
        hours = REMINDERS_HOURS.get(key, 6)
        await set_default_reminder(True, hours)
        msg = f"Напоминания по умолчанию: каждые {hours} ч."

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        msg,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Назад", callback_data="glpi:remdef")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ═══════════════════════════════════════════════════════════════════
#  TICKETS
# ═══════════════════════════════════════════════════════════════════


ASSIGNEES = {
    "boss": "Шеф",
    "garrison": "Мистер Гаррисон",
    "butters": "Баттерс",
    "stan": "Стэн",
    "wendy": "Вэнди",
    "kyle": "Кайл",
}

REMINDERS_HOURS = {
    "2h": 2,
    "6h": 6,
    "24h": 24,
}


def _assign_keyboard(h: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="Шеф", callback_data=f"glpi:tassign:{h}:boss")],
        [InlineKeyboardButton(text="Мистер Гаррисон", callback_data=f"glpi:tassign:{h}:garrison")],
        [InlineKeyboardButton(text="Баттерс", callback_data=f"glpi:tassign:{h}:butters")],
        [InlineKeyboardButton(text="Стэн", callback_data=f"glpi:tassign:{h}:stan")],
        [InlineKeyboardButton(text="Вэнди", callback_data=f"glpi:tassign:{h}:wendy")],
        [InlineKeyboardButton(text="Кайл", callback_data=f"glpi:tassign:{h}:kyle")],
        [InlineKeyboardButton(text="← К заявке", callback_data=f"glpi:tview:{h}")],
    ]
    return _with_main_menu(rows)


def _reminder_keyboard(h: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="Каждые 2ч", callback_data=f"glpi:trem:{h}:2h")],
        [InlineKeyboardButton(text="Каждые 6ч", callback_data=f"glpi:trem:{h}:6h")],
        [InlineKeyboardButton(text="Каждые 24ч", callback_data=f"glpi:trem:{h}:24h")],
        [InlineKeyboardButton(text="🛑 Отключить", callback_data=f"glpi:trem:{h}:off")],
        [InlineKeyboardButton(text="← К заявке", callback_data=f"glpi:tview:{h}")],
    ]
    return _with_main_menu(rows)


def _tickets_menu_kb() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🆕 Новые", callback_data="glpi:tlist:new:0"),
            InlineKeyboardButton(text="🛠️ В работе", callback_data="glpi:tlist:work:0"),
        ],
        [
            InlineKeyboardButton(text="✅ Решена", callback_data="glpi:tlist:solved:0"),
            InlineKeyboardButton(text="🗄️ Архив (закрытые)", callback_data="glpi:tlist:closed:0"),
        ],
        [
            InlineKeyboardButton(text="⚡ Экспресс-заявка", callback_data="glpi:tnewx"),
            InlineKeyboardButton(text="➕ Создать заявку", callback_data="glpi:tnew"),
        ],
        [
            InlineKeyboardButton(text="🔄 Обновить", callback_data="glpi:tdash"),
        ],
        [
            InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
        ],
    ]
    return _with_main_menu(rows)


GLPI_TIPS = (
    "\n<i>💡 /new Текст — мгновенная заявка с оповещением всех</i>"
)

# Group forum topic where the bot may operate (discussion thread).
# Configured via BOT_DASHBOARD_CHAT_ID / BOT_DASHBOARD_THREAD_ID in .env.
DASHBOARD_CHAT_ID = settings.bot.dashboard_chat_id
DASHBOARD_THREAD_ID = settings.bot.dashboard_thread_id

# Persisted message IDs in glpi_settings
_DASHBOARD_SETTINGS_KEY = "pinned_glpi_dashboard_message_id"
_DASHBOARD_NAV_SETTINGS_KEY = "pinned_glpi_dashboard_nav_message_id"
_GLPI_TOPIC_MENU_SETTINGS_KEY = "glpi_topic_menu_message_id"


async def _get_glpi_setting_int(key: str) -> int | None:
    try:
        async with aiosqlite.connect(settings.db.resolved_path) as db:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS glpi_settings (key TEXT PRIMARY KEY, value TEXT)"
            )
            cur = await db.execute("SELECT value FROM glpi_settings WHERE key = ?", (key,))
            row = await cur.fetchone()
            if not row or not row[0]:
                return None
            try:
                return int(row[0])
            except Exception:
                return None
    except Exception:
        return None


async def get_pinned_dashboard_message_id() -> int | None:
    return await _get_glpi_setting_int(_DASHBOARD_SETTINGS_KEY)


async def get_pinned_dashboard_nav_message_id() -> int | None:
    return await _get_glpi_setting_int(_DASHBOARD_NAV_SETTINGS_KEY)


async def get_glpi_topic_menu_message_id() -> int | None:
    return await _get_glpi_setting_int(_GLPI_TOPIC_MENU_SETTINGS_KEY)


async def _set_glpi_setting_int(key: str, value: int) -> None:
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS glpi_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        await db.execute(
            "INSERT OR REPLACE INTO glpi_settings (key, value) VALUES (?, ?)",
            (key, str(int(value))),
        )
        await db.commit()


async def _set_pinned_dashboard_message_id(message_id: int) -> None:
    await _set_glpi_setting_int(_DASHBOARD_SETTINGS_KEY, message_id)


async def _set_pinned_dashboard_nav_message_id(message_id: int) -> None:
    await _set_glpi_setting_int(_DASHBOARD_NAV_SETTINGS_KEY, message_id)


def build_pinned_dashboard_kb() -> InlineKeyboardMarkup:
    # No close button: the dashboard must stay.
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="glpi:dash:refresh")],
    ])


def build_pinned_dashboard_nav_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🆕 Новые", callback_data="glpi:dash:list:new:0"),
            InlineKeyboardButton(text="🛠️ В работе", callback_data="glpi:dash:list:work:0"),
        ],
        [
            InlineKeyboardButton(text="✅ Решена", callback_data="glpi:dash:list:solved:0"),
            InlineKeyboardButton(text="🗄️ Закрытые", callback_data="glpi:dash:list:closed:0"),
        ],
        [InlineKeyboardButton(text="🔄 Обновить дашборд", callback_data="glpi:dash:refresh")],
    ])


def build_pinned_dashboard_list_kb(status: str, page: int, total: int) -> InlineKeyboardMarkup:
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))

    nav: list[InlineKeyboardButton] = []
    if total_pages > 1 and page > 0:
        nav.append(InlineKeyboardButton(text="◀", callback_data=f"glpi:dash:list:{status}:{page - 1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if total_pages > 1 and page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="▶", callback_data=f"glpi:dash:list:{status}:{page + 1}"))

    rows: list[list[InlineKeyboardButton]] = []
    if nav:
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Меню", callback_data="glpi:dash:menu")])
    rows.append([InlineKeyboardButton(text="🔄 Обновить дашборд", callback_data="glpi:dash:refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_pinned_dashboard_tickets_kb(tickets: list, page: int, status: str) -> InlineKeyboardMarkup:
    total = len(tickets)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = tickets[start:end]

    rows: list[list[InlineKeyboardButton]] = []
    for t in page_items:
        tid = int(t.get("id", 0) or 0)
        name = (t.get("name") or "?")[:35]
        rows.append([InlineKeyboardButton(text=name, callback_data=f"glpi:tviewid:{tid}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"glpi:dash:list:{status}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"glpi:dash:list:{status}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Меню", callback_data="glpi:dash:menu")])
    rows.append([InlineKeyboardButton(text="🔄 Обновить дашборд", callback_data="glpi:dash:refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _compose_tickets_dashboard_text() -> str:
    new_tickets, err_new = await glpi.get_tickets(status="new", limit=50)
    work_tickets, err_work = await glpi.get_tickets(status="work", limit=50)
    solved_tickets, err_solved = await glpi.get_tickets(status="solved", limit=50)
    closed_tickets, err_closed = await glpi.get_tickets(status="closed", limit=50)

    if err_new or err_work or err_solved or err_closed:
        return (
            "<b>📊 Заявки — Дашборд</b>\n\n"
            "⚠️ Не удалось загрузить заявки из GLPI." + GLPI_TIPS
        )

    new_tickets = new_tickets or []
    work_tickets = work_tickets or []
    solved_tickets = solved_tickets or []
    closed_tickets = closed_tickets or []

    # Find unassigned new tickets (no assignee in store)
    unassigned_new = []
    for t in new_tickets:
        tid = t.get("id")
        if tid and not store.get(tid):
            unassigned_new.append(t)

    # Count load per assignee (work tickets only)
    load: dict[str, int] = {}
    unassigned_work = []
    for t in work_tickets:
        tid = t.get("id")
        assn = store.get(tid) if tid else None
        if assn:
            name = assn.get("assignee", "?")
            load[name] = load.get(name, 0) + 1
        elif tid:
            unassigned_work.append(t)

    lines = ["<b>📊 Заявки — Дашборд</b>", ""]
    lines.append(f"🆕 Открытые (новые): <b>{len(new_tickets)}</b>")
    lines.append(f"🛠️ В работе: <b>{len(work_tickets)}</b>")
    lines.append(f"✅ Решена: <b>{len(solved_tickets)}</b>")
    lines.append(f"🗄️ Закрытые (архив): <b>{len(closed_tickets)}</b>")

    if unassigned_new:
        lines.append("")
        lines.append("⚠️ <b>Без исполнителя (новые):</b>")
        for t in unassigned_new[:3]:
            name = (t.get("name") or "Без названия")[:40]
            si = TICKET_STATUS_ICON.get(int(t.get("status", 1) or 1), "")
            pi = PRIORITY_ICON.get(int(t.get("priority", 3) or 3), "")
            lines.append(f"  {si} {pi} {_esc(name)}")
        if len(unassigned_new) > 3:
            lines.append(f"  ... и ещё {len(unassigned_new) - 3}")

    if unassigned_work:
        lines.append("")
        lines.append(f"⚠️ <b>В работе без исполнителя (в боте):</b> {len(unassigned_work)}")

    if load:
        lines.append("")
        lines.append("👥 <b>Нагрузка (в работе):</b>")
        sorted_load = sorted(load.items(), key=lambda x: -x[1])
        parts = [f"{_esc(n)} — {c}" for n, c in sorted_load]
        lines.append("  " + " | ".join(parts))

    idle = [name for name in CHARACTER_HANDLES.keys() if load.get(name, 0) == 0]
    lines.append("")
    if idle:
        lines.append("😴 <b>Бездельничают:</b> " + ", ".join(_esc(x) for x in idle))
    else:
        lines.append("😴 <b>Бездельничают:</b> нет")

    lines.append(GLPI_TIPS)
    return "\n".join(lines)


async def ensure_pinned_dashboard(bot: Bot) -> None:
    """On restart, post the GLPI menu into the group discussion topic.

    This is equivalent to "OWNER wrote /glpi" but without requiring any user update.
    The message is kept and updated via edit (no restart spam).
    """
    text = GLPI_MENU_TEXT
    kb = build_glpi_menu_kb_topic()

    mid = await get_glpi_topic_menu_message_id()
    if mid:
        try:
            await bot.edit_message_text(
                chat_id=DASHBOARD_CHAT_ID,
                message_id=mid,
                text=text,
                parse_mode="HTML",
                reply_markup=kb,
            )
        except Exception:
            mid = None

    if not mid:
        msg = await bot.send_message(
            chat_id=DASHBOARD_CHAT_ID,
            message_thread_id=DASHBOARD_THREAD_ID,
            text=text,
            parse_mode="HTML",
            reply_markup=kb,
        )
        mid = msg.message_id
        await _set_glpi_setting_int(_GLPI_TOPIC_MENU_SETTINGS_KEY, mid)

    try:
        await bot.pin_chat_message(
            chat_id=DASHBOARD_CHAT_ID,
            message_id=mid,
            disable_notification=True,
        )
    except Exception:
        pass

    return


@router.callback_query(F.data == "glpi:dash:refresh")
async def callback_dash_refresh(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer("Обновляю…")
    await state.clear()
    # Refresh both: pinned dashboard + nav menu.
    await ensure_pinned_dashboard(callback.bot)


@router.callback_query(F.data == "glpi:dash:menu")
async def callback_dash_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.clear()
    await _safe_edit_text(
        callback.message,  # type: ignore[arg-type]
        "<b>🎛️ Навигация по заявкам</b>\nВыберите раздел:",
        parse_mode="HTML",
        reply_markup=build_pinned_dashboard_nav_kb(),
    )


@router.callback_query(F.data.regexp(r"^glpi:dash:list:(new|work|solved|closed):(\d+)$"))
async def callback_dash_list(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:dash:list:(new|work|solved|closed):(\d+)$", callback.data or "")
    if not match:
        return
    status, page = match.group(1), int(match.group(2))
    await callback.answer()

    tickets, error = await glpi.get_tickets(status=status, limit=50)
    if error or tickets is None:
        await callback.answer("Ошибка загрузки заявок.", show_alert=True)
        return

    await _cache_items(state, tickets, "ticket")
    await state.update_data(ticket_status=status)

    # Render list in the NAV message (second message).
    await _safe_edit_text(
        callback.message,  # type: ignore[arg-type]
        _build_tickets_text(tickets, page=page, status=status),
        parse_mode="HTML",
        reply_markup=build_pinned_dashboard_tickets_kb(tickets, page=page, status=status),
    )


async def _render_tickets_dashboard(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = await _compose_tickets_dashboard_text()

    await _safe_edit_text(
        callback.message,  # type: ignore[arg-type]
        text,
        parse_mode="HTML",
        reply_markup=_tickets_menu_kb(),
    )


@router.callback_query(F.data == "glpi:tickets")
async def callback_tickets_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await _render_tickets_dashboard(callback, state)


@router.callback_query(F.data == "glpi:tdash")
async def callback_tickets_dashboard_refresh(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer("Обновляю…")
    await _render_tickets_dashboard(callback, state)


# ── Ticket List ──────────────────────────────────────────────────


def _build_tickets_text(tickets: list, page: int, status: str) -> str:
    total = len(tickets)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = tickets[start:end]

    status_labels = {
        "new": "Новые",
        "work": "В работе",
        "solved": "Решена",
        "closed": "Архив (закрытые)",
        "open": "Все открытые",
        "my": "Мои активные",
        "all": "Активные (legacy)",
        "archive": "Архив (legacy)",
    }
    status_label = status_labels.get(status, "Заявки")
    header = f"Заявки ({status_label}) — {total}, стр. {page + 1}/{total_pages}"

    lines = [f"<b>{header}</b>", ""]

    for i, t in enumerate(page_items, start=start + 1):
        name = (t.get("name") or "Без названия")[:50]
        priority = PRIORITY_NAMES.get(t.get("priority", 3), "?")
        st = TICKET_STATUS.get(t.get("status", 1), "?")
        si = TICKET_STATUS_ICON.get(t.get("status", 1), "")
        pi = PRIORITY_ICON.get(t.get("priority", 3), "")
        assn = store.get(t.get("id"))
        who = f" | 👤 {_esc(assn['assignee'])}" if assn else " | ⚠️ нет исп."
        lines.append(f"  {i}. {si} {pi} <b>{_esc(name)}</b>\n      {st} | {priority}{who}")

    if not page_items:
        lines.append("  (заявки не найдены)")

    return "\n".join(lines)


def _build_tickets_kb(tickets: list, page: int, status: str) -> InlineKeyboardMarkup:
    total = len(tickets)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = tickets[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    for t in page_items:
        tid = int(t.get("id", 0) or 0)
        name = (t.get("name") or "?")[:35]
        rows.append([InlineKeyboardButton(text=name, callback_data=f"glpi:tviewid:{tid}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"glpi:tlist:{status}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"glpi:tlist:{status}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="🔄 Обновить", callback_data=f"glpi:trefresh:{status}")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="glpi:tickets")])
    return _with_main_menu(rows)


@router.callback_query(F.data.regexp(r"^glpi:tlist:(new|work|solved|closed|open|my|all|archive):(\d+)$"))
async def callback_ticket_list(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:tlist:(new|work|solved|closed|open|my|all|archive):(\d+)$", callback.data or "")
    if not match:
        return
    status, page = match.group(1), int(match.group(2))
    await callback.answer()

    data = await state.get_data()
    tickets = data.get("ticket_items", [])
    cached_status = data.get("ticket_status", "")

    # Always refresh on first page to show new tickets
    if page == 0 or not tickets or cached_status != status:
        tickets, error = await glpi.get_tickets(status=status, limit=50)
        if error or tickets is None:
            await _safe_edit_text(callback.message,   # type: ignore[union-attr]
                format_operation_error("заявки", error or "Ошибка"),
                parse_mode="HTML",
            )
            return
        await _cache_items(state, tickets, "ticket")
        await state.update_data(ticket_status=status)

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_tickets_text(tickets, page, status),
        parse_mode="HTML",
        reply_markup=_build_tickets_kb(tickets, page, status),
    )


# ── Ticket View ──────────────────────────────────────────────────


def _ticket_view_kb(tid: int, h: str, status_code: int | None = None) -> InlineKeyboardMarkup:
    """Ticket management keyboard.

    status_code:
    - None: generic view
    - 6 (closed): show "reopen"
    """
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="\u270f\ufe0f Редактировать", callback_data=f"glpi:tedit:{h}"),
            InlineKeyboardButton(text="\U0001f4ac Комментарий", callback_data=f"glpi:tfollowup:{h}"),
        ],
    ]

    if status_code == 6:
        rows.append([
            InlineKeyboardButton(text="\u267b\ufe0f Открыть заново", callback_data=f"glpi:treopen:{h}"),
        ])
    elif status_code == 5:
        # Solved: allow either close to archive or return back to work.
        rows.append([
            InlineKeyboardButton(text="\u21a9\ufe0f Вернуть в работу", callback_data=f"glpi:tbackwork:{h}"),
        ])
        rows.append([
            InlineKeyboardButton(text="\U0001f512 Закрыть (в архив)", callback_data=f"glpi:tclose:{h}"),
        ])
    else:
        rows.append([
            InlineKeyboardButton(text="\U0001f64b Взять на себя", callback_data=f"glpi:tme:{h}"),
            InlineKeyboardButton(text="\u2705 Завершить", callback_data=f"glpi:tsolveid:{tid}"),
        ])

        rows.append([
            InlineKeyboardButton(text="\U0001f464 Назначить", callback_data=f"glpi:tassign:{h}:menu"),
            InlineKeyboardButton(text="\u23f0 Напоминание", callback_data=f"glpi:trem:{h}:menu"),
        ])

    rows.extend([
        [
            InlineKeyboardButton(text="\U0001f4ca Статус заявки", callback_data=f"glpi:tstatus:{h}"),
            InlineKeyboardButton(text="\U0001f4dc История", callback_data=f"glpi:thist:{h}"),
        ],
        [
            InlineKeyboardButton(text="\U0001f440 Наблюдать", callback_data=f"glpi:twatch:{h}"),
            InlineKeyboardButton(text="\U0001f5d1 Удалить", callback_data=f"glpi:tdel:{h}"),
        ],
        [
            InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets"),
        ],
    ])

    return _with_main_menu(rows)


@router.callback_query(F.data.regexp(r"^glpi:trefresh:(new|work|solved|closed|open|my|all|archive)$"))
async def callback_ticket_refresh(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:trefresh:(new|work|solved|closed|open|my|all|archive)$", callback.data or "")
    if not match:
        return
    status = match.group(1)
    await callback.answer()

    tickets, error = await glpi.get_tickets(status=status, limit=50)
    if error or tickets is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявки", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await _cache_items(state, tickets, "ticket")
    await state.update_data(ticket_status=status)

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_tickets_text(tickets, page=0, status=status),
        parse_mode="HTML",
        reply_markup=_build_tickets_kb(tickets, page=0, status=status),
    )


@router.callback_query(F.data.regexp(r"^glpi:tme:[a-f0-9]{8}$"))
async def callback_ticket_take_me(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    # If the ticket is solved/closed, don't "take" it implicitly.
    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status in (5, 6):
        await callback.answer("Заявка уже решена/закрыта.", show_alert=True)
        return

    # Taking a ticket moves it to "В работе" in GLPI.
    ok, err = await glpi.update_ticket(tid, {"status": 2})
    if not ok:
        await callback.answer("Не удалось обновить статус в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка смены статуса при 'Взять на себя': {err}")
        return

    title = ticket.get("name") or "Без названия"
    description = ticket.get("content") or ""

    user = callback.from_user
    assignee = resolve_assignee(user.username if user else None, user.full_name if user else None)
    assignee_id = user.id if user else None
    user_name = user.full_name if user else "Unknown"

    store.assign(tid, assignee, title, user_name, assignee_user_id=assignee_id)
    await persist_assignment(tid, assignee, title, user_name, assignee_user_id=assignee_id)
    await record_history(tid, f"Взята на себя: {assignee}")

    await announce_assignment(callback.bot, tid, title, description, assignee, user_name)
    await notify_assignee_dm(callback.bot, tid, title, description, assignee, user_id=assignee_id)

    enabled, hours = await get_default_reminder()
    if enabled:
        await schedule_reminder(callback.bot, tid, title, assignee, hours)
        await schedule_reminder_dm(callback.bot, tid, title, assignee, hours, user_id=assignee_id)

    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_take",
        f"ticket={tid}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"✅ Взято на себя: <b>{_esc(assignee)}</b>\nЗаявка: <b>#{tid}</b> — {_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=2),
    )


@router.callback_query(F.data.regexp(r"^glpi:tclose:[a-f0-9]{8}$"))
async def callback_ticket_close(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await callback.answer("Ошибка загрузки заявки.", show_alert=True)
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status == 6:
        await callback.answer("Заявка уже закрыта.", show_alert=True)
        return

    if cur_status != 5:
        await callback.answer("Закрыть в архив можно только после статуса 'Решена'.", show_alert=True)
        return

    success, err = await glpi.update_ticket(tid, {"status": 6})
    if not success:
        await callback.answer("Не удалось закрыть заявку в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка закрытия: {err}")
        return

    title = ticket.get("name") or "Без названия"
    assn = store.get(tid)
    assignee = assn.get("assignee") if assn else "(не назначен)"

    # Closed tickets should not spam reminders.
    try:
        await cancel_reminder(callback.bot, tid, title, assignee)
        await cancel_reminder_dm(callback.bot, tid, title, assignee)
    except Exception:
        pass

    await record_history(tid, "Закрыта (Архив)")
    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_close",
        f"ticket={tid}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"\U0001f512 Заявка <b>#{tid}</b> закрыта (архив).\n{_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=6),
    )


@router.callback_query(F.data.regexp(r"^glpi:tcloseid:(\d+)$"))
async def callback_ticket_close_id(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:tcloseid:(\d+)$", callback.data or "")
    if not match:
        return
    tid = int(match.group(1))
    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await callback.answer("Ошибка загрузки заявки.", show_alert=True)
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status == 6:
        await callback.answer("Заявка уже закрыта.", show_alert=True)
        return

    if cur_status != 5:
        await callback.answer("Закрыть в архив можно только после статуса 'Решена'.", show_alert=True)
        return

    success, err = await glpi.update_ticket(tid, {"status": 6})
    if not success:
        await callback.answer("Не удалось закрыть заявку в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка закрытия: {err}")
        return

    h = _hash8(tid)
    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    cache[h] = tid
    await state.update_data(ticket_cache=cache)

    title = ticket.get("name") or "Без названия"
    assn = store.get(tid)
    assignee = assn.get("assignee") if assn else "(не назначен)"
    try:
        await cancel_reminder(callback.bot, tid, title, assignee)
        await cancel_reminder_dm(callback.bot, tid, title, assignee)
    except Exception:
        pass

    await record_history(tid, "Закрыта (Архив)")

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"\U0001f512 Заявка <b>#{tid}</b> закрыта (архив).\n{_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=6),
    )


@router.callback_query(F.data.regexp(r"^glpi:tbackwork:[a-f0-9]{8}$"))
async def callback_ticket_back_to_work(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await callback.answer("Ошибка загрузки заявки.", show_alert=True)
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status != 5:
        await callback.answer("Вернуть в работу можно только из статуса 'Решена'.", show_alert=True)
        return

    success, err = await glpi.update_ticket(tid, {"status": 2})
    if not success:
        await callback.answer("Не удалось вернуть в работу в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка возврата в работу: {err}")
        return

    title = ticket.get("name") or "Без названия"
    await record_history(tid, "Возвращена в работу")

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"\u21a9\ufe0f Заявка <b>#{tid}</b> возвращена в работу.\n{_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=2),
    )


@router.callback_query(F.data.regexp(r"^glpi:tbackworkid:(\d+)$"))
async def callback_ticket_back_to_work_id(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:tbackworkid:(\d+)$", callback.data or "")
    if not match:
        return
    tid = int(match.group(1))
    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await callback.answer("Ошибка загрузки заявки.", show_alert=True)
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status != 5:
        await callback.answer("Вернуть в работу можно только из статуса 'Решена'.", show_alert=True)
        return

    success, err = await glpi.update_ticket(tid, {"status": 2})
    if not success:
        await callback.answer("Не удалось вернуть в работу в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка возврата в работу: {err}")
        return

    h = _hash8(tid)
    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    cache[h] = tid
    await state.update_data(ticket_cache=cache)

    title = ticket.get("name") or "Без названия"
    await record_history(tid, "Возвращена в работу")

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"\u21a9\ufe0f Заявка <b>#{tid}</b> возвращена в работу.\n{_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=2),
    )


@router.callback_query(F.data.regexp(r"^glpi:treopen:[a-f0-9]{8}$"))
async def callback_ticket_reopen(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await callback.answer("Ошибка загрузки заявки.", show_alert=True)
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status != 6:
        await callback.answer("Открыть заново можно только закрытую заявку.", show_alert=True)
        return

    success, err = await glpi.update_ticket(tid, {"status": 1})
    if not success:
        await callback.answer("Не удалось открыть заново в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка переоткрытия: {err}")
        return

    # Reopen means "new" and unassigned.
    await clear_assignment(tid)

    title = ticket.get("name") or "Без названия"
    await record_history(tid, "Открыта заново (Новая)")
    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_reopen",
        f"ticket={tid}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"\u267b\ufe0f Заявка <b>#{tid}</b> открыта заново (Новая).\n{_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=1),
    )


@router.callback_query(F.data.regexp(r"^glpi:tassign:[a-f0-9]{8}:menu$"))
async def callback_ticket_assign_menu(callback: CallbackQuery) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()
    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        "Выберите исполнителя (игровое назначение):",
        reply_markup=_assign_keyboard(h),
    )


@router.callback_query(F.data.regexp(r"^glpi:tassign:[a-f0-9]{8}:(boss|garrison|butters|stan|wendy|kyle)$"))
async def callback_ticket_assign(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 4:
        return
    h = parts[2]
    who_key = parts[3]
    assignee = ASSIGNEES.get(who_key, "?")

    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)
    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status in (5, 6):
        await callback.answer("Заявка уже решена/закрыта.", show_alert=True)
        return

    # Assigning a ticket always moves it to "В работе".
    ok, err = await glpi.update_ticket(tid, {"status": 2})
    if not ok:
        await callback.answer("Не удалось обновить статус в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка смены статуса при назначении: {err}")
        return

    title = ticket.get("name") or "Без названия"
    user_name = callback.from_user.full_name if callback.from_user else "Unknown"

    assignee_user_id = get_assignee_user_id(assignee)
    store.assign(tid, assignee, title, user_name, assignee_user_id=assignee_user_id)
    await persist_assignment(tid, assignee, title, user_name, assignee_user_id=assignee_user_id)
    await record_history(tid, f"Назначен: {assignee} (статус: В работе)")

    description = ticket.get("content") or ""
    await announce_assignment(callback.bot, tid, title, description, assignee, user_name)
    await notify_assignee_dm(
        callback.bot,
        tid,
        title,
        description,
        assignee,
        user_id=assignee_user_id or None,
    )

    enabled, hours = await get_default_reminder()
    if enabled:
        await schedule_reminder(callback.bot, tid, title, assignee, hours)
        await schedule_reminder_dm(
            callback.bot, tid, title, assignee, hours, user_id=assignee_user_id or None
        )

    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_assign",
        f"ticket={tid} assignee={assignee}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"✅ <b>Назначено:</b> {_esc(assignee)}\n"
        f"Статус: <b>В работе</b>\n"
        f"Заявка: <b>#{tid}</b> — {_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=2),
    )


@router.callback_query(F.data.regexp(r"^glpi:tassignx:(\d+):(boss|garrison|butters|stan|wendy|kyle)$"))
async def callback_ticket_assign_express(callback: CallbackQuery) -> None:
    """Assign from express flow using explicit ticket id (without FSM cache)."""
    parts = (callback.data or "").split(":")
    logger.debug(
        "GLPI express assign click: user_id=%s chat_id=%s data=%s",
        callback.from_user.id if callback.from_user else None,
        callback.message.chat.id if callback.message and callback.message.chat else None,
        callback.data,
    )
    if len(parts) != 4:
        return

    tid = int(parts[2])
    who_key = parts[3]
    assignee = ASSIGNEES.get(who_key, "?")
    h = _hash8(tid)

    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    cur_status = int(ticket.get("status", 1) or 1)
    if cur_status in (5, 6):
        await callback.answer("Заявка уже решена/закрыта.", show_alert=True)
        return

    # Assigning a ticket always moves it to "В работе".
    ok, err = await glpi.update_ticket(tid, {"status": 2})
    if not ok:
        await callback.answer("Не удалось обновить статус в GLPI.", show_alert=True)
        if err:
            await record_history(tid, f"Ошибка смены статуса при назначении: {err}")
        return

    title = ticket.get("name") or "Без названия"
    user_name = callback.from_user.full_name if callback.from_user else "Unknown"

    assignee_user_id = get_assignee_user_id(assignee)
    store.assign(tid, assignee, title, user_name, assignee_user_id=assignee_user_id)
    await persist_assignment(tid, assignee, title, user_name, assignee_user_id=assignee_user_id)
    await record_history(tid, f"Назначен: {assignee} (статус: В работе)")

    description = ticket.get("content") or ""
    await announce_assignment(callback.bot, tid, title, description, assignee, user_name)
    await notify_assignee_dm(
        callback.bot,
        tid,
        title,
        description,
        assignee,
        user_id=assignee_user_id or None,
    )

    enabled, hours = await get_default_reminder()
    if enabled:
        await schedule_reminder(callback.bot, tid, title, assignee, hours)
        await schedule_reminder_dm(
            callback.bot, tid, title, assignee, hours, user_id=assignee_user_id or None
        )

    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_assign",
        f"ticket={tid} assignee={assignee}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"✅ <b>Назначено:</b> {_esc(assignee)}\n"
        f"Статус: <b>В работе</b>\n"
        f"Заявка: <b>#{tid}</b> — {_esc(title)}",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=2),
    )


@router.callback_query(F.data.regexp(r"^glpi:trem:[a-f0-9]{8}:menu$"))
async def callback_ticket_reminder_menu(callback: CallbackQuery) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()
    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        "Настроить напоминания:",
        reply_markup=_reminder_keyboard(h),
    )


@router.callback_query(F.data.regexp(r"^glpi:trem:[a-f0-9]{8}:(2h|6h|24h|off)$"))
async def callback_ticket_reminder_set(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 4:
        return
    h = parts[2]
    key = parts[3]

    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)
    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    title = ticket.get("name") or "Без названия"
    assn = store.get(tid)
    assignee = assn.get("assignee") if assn else "(не назначен)"

    if key == "off":
        await cancel_reminder(callback.bot, tid, title, assignee)
        msg = "Напоминание отключено."
    else:
        hours = REMINDERS_HOURS.get(key, 2)
        await schedule_reminder(callback.bot, tid, title, assignee, hours)
        msg = f"Напоминание установлено каждые {hours} ч."

    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_reminder",
        f"ticket={tid} channel={key}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{msg}\nЗаявка: <b>#{tid}</b> — { _esc(title) }",
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=int(ticket.get("status", 1) or 1)),
    )


@router.callback_query(F.data.regexp(r"^glpi:tremdm:(\d+):(2h|6h|24h|off)$"))
async def callback_ticket_reminder_dm(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 4:
        return
    tid = int(parts[2])
    key = parts[3]

    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    title = ticket.get("name") or "Без названия"
    assn = store.get(tid)
    assignee = assn.get("assignee") if assn else "(не назначен)"
    assignee_id = assn.get("assignee_user_id") if assn else None

    if key == "off":
        await cancel_reminder_dm(callback.bot, tid, title, assignee)
        msg = "Напоминание отключено."
    else:
        hours = REMINDERS_HOURS.get(key, 2)
        await schedule_reminder_dm(
            callback.bot, tid, title, assignee, hours, user_id=assignee_id or None
        )
        msg = f"Напоминание установлено каждые {hours} ч."

    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_reminder_dm",
        f"ticket={tid} dm={key}",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"{msg}\nЗаявка: <b>#{tid}</b> — { _esc(title) }",
        parse_mode="HTML",
    )


@router.callback_query(F.data.regexp(r"^glpi:taccept:(\d+)$"))
async def callback_ticket_accept(callback: CallbackQuery) -> None:
    tid = int((callback.data or "").split(":")[2])
    await callback.answer("Принято")

    user = callback.from_user
    assignee = resolve_assignee(user.username if user else None, user.full_name if user else None)

    await record_history(tid, f"Исполнитель принял заявку: {assignee}")
    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_accept",
        f"ticket={tid}",
        True,
        None,
        None,
    )

    ticket, _ = await glpi.get_ticket(tid)
    title = ticket.get("name") if ticket else "(без названия)"
    await announce_accept(callback.bot, tid, title or "(без названия)", assignee)

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"✅ Заявка <b>#{tid}</b> принята.\nЕсли нужно — включите напоминания ниже.",
        parse_mode="HTML",
    )


# ── DM Broadcast Actions ──────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:tgrab:(\d+)$"))
async def callback_ticket_grab(callback: CallbackQuery) -> None:
    """Take a ticket from DM broadcast (no FSM cache needed)."""
    tid = int((callback.data or "").split(":")[2])
    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    title = ticket.get("name") or "Без названия"
    description = ticket.get("content") or ""

    user = callback.from_user
    assignee = resolve_assignee(user.username if user else None, user.full_name if user else None)
    assignee_id = user.id if user else None
    user_name = user.full_name if user else "Unknown"

    store.assign(tid, assignee, title, user_name, assignee_user_id=assignee_id)
    await persist_assignment(tid, assignee, title, user_name, assignee_user_id=assignee_id)
    await record_history(tid, f"Взята на себя (из ЛС): {assignee}")

    await announce_assignment(callback.bot, tid, title, description, assignee, user_name)
    await notify_assignee_dm(callback.bot, tid, title, description, assignee, user_id=assignee_id)

    enabled, hours = await get_default_reminder()
    if enabled:
        await schedule_reminder(callback.bot, tid, title, assignee, hours)
        await schedule_reminder_dm(callback.bot, tid, title, assignee, hours, user_id=assignee_id)

    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_take",
        f"ticket={tid} (dm_broadcast)",
        True,
        None,
        None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"✅ Вы взяли заявку <b>#{tid}</b> — {_esc(title)}",
        parse_mode="HTML",
    )


@router.callback_query(F.data.regexp(r"^glpi:twatchid:(\d+)$"))
async def callback_ticket_watch_id(callback: CallbackQuery) -> None:
    """Watch a ticket from DM broadcast."""
    tid = int((callback.data or "").split(":")[2])
    await callback.answer()

    user = callback.from_user
    user_name = user.full_name if user else "Unknown"
    user_id = user.id if user else 0

    added = await add_watcher(tid, user_id, user_name)
    if added:
        await record_history(tid, f"Наблюдатель (из ЛС): {user_name}")

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"👀 Вы наблюдаете за заявкой <b>#{tid}</b>",
        parse_mode="HTML",
    )


@router.callback_query(F.data == "glpi:tdismiss")
async def callback_ticket_dismiss(callback: CallbackQuery) -> None:
    """Dismiss a ticket notification from DM broadcast."""
    await callback.answer()
    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        "Скрыто ✓",
    )


@router.callback_query(F.data.regexp(r"^glpi:tviewid:(\d+)$"))
async def callback_ticket_view_id(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:tviewid:(\d+)$", callback.data or "")
    if not match:
        return
    tid = int(match.group(1))
    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    h = _hash8(tid)
    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    cache[h] = tid
    await state.update_data(ticket_cache=cache)

    name = ticket.get("name") or "Без названия"
    content = _strip_html(ticket.get("content", ""))[:2000]
    st_code = ticket.get("status", 1)
    pr_code = ticket.get("priority", 3)
    status = TICKET_STATUS.get(st_code, "?")
    priority = PRIORITY_NAMES.get(pr_code, "?")
    si = TICKET_STATUS_ICON.get(st_code, "")
    pi = PRIORITY_ICON.get(pr_code, "")
    date = (ticket.get("date") or "")[:16]
    date_mod = (ticket.get("date_mod") or "")[:16]

    assn = store.get(tid)
    if assn and assn.get("assignee"):
        assignee_line = f"\U0001f464 Исполнитель: <b>{_esc(assn['assignee'])}</b>\n"
    else:
        assignee_line = "\u26a0\ufe0f Исполнитель: <b>не назначен</b>\n"

    text = (
        f"<b>Заявка #{tid}</b>\n\n"
        f"<b>{_esc(name)}</b>\n\n"
        f"{si} Статус: {status}\n"
        f"{pi} Приоритет: {priority}\n"
        f"{assignee_line}"
        f"Создана: {date}\n"
        f"Изменена: {date_mod}\n\n"
        f"<b>Описание:</b>\n{_esc(content)}"
    )

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        text[:4000],
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=int(st_code or 1)),
    )


@router.callback_query(F.data.regexp(r"^glpi:thist:[a-f0-9]{8}$"))
async def callback_ticket_history(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    rows = await get_ticket_history(tid, limit=30)
    if not rows:
        text = f"<b>История заявки #{tid}</b>\n\n(записей нет)"
    else:
        lines = [f"<b>История заявки #{tid}</b>", ""]
        for i, r in enumerate(rows, 1):
            ts = r.get("ts", "")
            ev = r.get("event", "")
            lines.append(f"  {i}. { _esc(ts) } — {_esc(ev)}")
        text = "\n".join(lines)

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        text[:4000],
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К заявке", callback_data=f"glpi:tview:{h}")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^glpi:tstatus:[a-f0-9]{8}$"))
async def callback_ticket_status(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "glpi_status",
            f"ticket={tid}",
            False,
            error or "Ошибка",
            None,
        )
        return

    name = ticket.get("name") or "Без названия"
    content = _strip_html(ticket.get("content", ""))
    status = TICKET_STATUS.get(ticket.get("status", 1), "?")
    priority = PRIORITY_NAMES.get(ticket.get("priority", 3), "?")
    date_raw = ticket.get("date") or ""
    if not date_raw:
        date_raw = ticket.get("date_mod") or ""
    created = _parse_glpi_datetime(date_raw)
    age_text = _format_age(created)

    assn = store.get(tid)
    assignee = assn.get("assignee") if assn else None
    assignee_line = (
        f"\U0001f464 Исполнитель: <b>{_esc(assignee)}</b>\n" if assignee
        else "\u26a0\ufe0f Исполнитель: <b>не назначен</b>\n"
    )

    text = (
        f"<b>Статус заявки #{tid}</b>\n\n"
        f"<b>{_esc(name)}</b>\n\n"
        f"Статус: <b>{status}</b>\n"
        f"Приоритет: <b>{priority}</b>\n"
        f"{assignee_line}"
        f"Открыта: <b>{age_text}</b>\n\n"
        f"<b>Описание:</b>\n{_esc(content)[:3500]}"
    )

    await record_history(tid, "Запрошен статус")
    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_status",
        f"ticket={tid}",
        True,
        None,
        None,
    )

    await announce_status(
        callback.bot,
        tid,
        name,
        status,
        age_text,
        assignee,
        content,
    )

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=int(ticket.get("status", 1) or 1)),
    )


@router.callback_query(F.data.regexp(r"^glpi:tview:[a-f0-9]{8}$"))
async def callback_ticket_view(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена в кэше.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await state.update_data(current_ticket_id=tid)

    name = ticket.get("name") or "Без названия"
    content = _strip_html(ticket.get("content", ""))[:2000]
    st_code = ticket.get("status", 1)
    pr_code = ticket.get("priority", 3)
    status = TICKET_STATUS.get(st_code, "?")
    priority = PRIORITY_NAMES.get(pr_code, "?")
    si = TICKET_STATUS_ICON.get(st_code, "")
    pi = PRIORITY_ICON.get(pr_code, "")
    date = (ticket.get("date") or "")[:16]
    date_mod = (ticket.get("date_mod") or "")[:16]

    assn = store.get(tid)
    if assn and assn.get("assignee"):
        assignee_line = f"\U0001f464 Исполнитель: <b>{_esc(assn['assignee'])}</b>\n"
    else:
        assignee_line = "\u26a0\ufe0f Исполнитель: <b>не назначен</b>\n"

    text = (
        f"<b>Заявка #{tid}</b>\n\n"
        f"<b>{_esc(name)}</b>\n\n"
        f"{si} Статус: {status}\n"
        f"{pi} Приоритет: {priority}\n"
        f"{assignee_line}"
        f"Создана: {date}\n"
        f"Изменена: {date_mod}\n\n"
        f"<b>Описание:</b>\n{_esc(content)}"
    )

    await notify_admin_action(
        callback.bot, callback.from_user,
        "Просмотр заявки GLPI",
        f"Заявка: {name} (ID: {tid})",
    )

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        text[:4000],
        parse_mode="HTML",
        reply_markup=_ticket_view_kb(tid, h, status_code=int(st_code or 1)),
    )


# ── Ticket Create ────────────────────────────────────────────────


@router.callback_query(F.data == "glpi:tnew")
async def callback_ticket_new(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(TicketCreateFSM.waiting_for_name)
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>Создание заявки</b>\n\n"
        "Введите название заявки:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="glpi:tickets")],
        ]),
    )


# ── Express / /new ───────────────────────────────────────────────


def _express_assign_kb(ticket_id: int) -> InlineKeyboardMarkup:
    """Keyboard: pick assignee or send to everyone."""
    rows = [
        [InlineKeyboardButton(text="📢 Всем", callback_data=f"glpi:txall:{ticket_id}")],
        [InlineKeyboardButton(text="Шеф", callback_data=f"glpi:tassignx:{ticket_id}:boss")],
        [InlineKeyboardButton(text="Мистер Гаррисон", callback_data=f"glpi:tassignx:{ticket_id}:garrison")],
        [InlineKeyboardButton(text="Баттерс", callback_data=f"glpi:tassignx:{ticket_id}:butters")],
        [InlineKeyboardButton(text="Стэн", callback_data=f"glpi:tassignx:{ticket_id}:stan")],
        [InlineKeyboardButton(text="Вэнди", callback_data=f"glpi:tassignx:{ticket_id}:wendy")],
        [InlineKeyboardButton(text="Кайл", callback_data=f"glpi:tassignx:{ticket_id}:kyle")],
        [InlineKeyboardButton(text="← К заявкам", callback_data="glpi:tickets")],
    ]
    return _with_main_menu(rows)


async def _do_express_create(
    bot: Any, user: Any, name: str,
) -> tuple[int | None, str | None]:
    """Create ticket + broadcast + log. Returns (ticket_id, error)."""
    ticket_id, error = await glpi.create_ticket(name=name, content=name, priority=3)
    if error or ticket_id is None:
        await log_user_action(
            user.id, user.full_name,
            "glpi_create_ticket_express", f"name={name[:50]}",
            False, error or "Ошибка", None,
        )
        return None, error

    await notify_admin_action(
        bot, user, "Экспресс-заявка GLPI", f"ID: {ticket_id}, Название: {name}",
    )
    await log_user_action(
        user.id, user.full_name,
        "glpi_create_ticket_express", f"ticket={ticket_id} name={name[:50]}",
        True, None, None,
    )
    await record_history(ticket_id, "Создана экспресс-заявка")
    await broadcast_new_ticket(
        bot, ticket_id, name, name, PRIORITY_NAMES.get(3, "Средний"),
    )
    return ticket_id, None


@router.message(Command("new"))
async def cmd_new_ticket(message: Message, command: CommandObject, state: FSMContext) -> None:
    """/new Текст — мгновенное создание заявки без FSM."""
    await state.clear()
    name = (command.args or "").strip() if command else ""
    if len(name) < 3:
        await message.answer(
            "<b>Использование:</b> <code>/new Текст заявки</code>\n\n"
            "Пример: <code>/new Не работает принтер в 305</code>\n\n"
            "Заявка создаётся мгновенно с оповещением всех участников.",
            parse_mode="HTML",
        )
        return

    wait_msg = await message.answer("Создаю заявку...")
    ticket_id, error = await _do_express_create(message.bot, message.from_user, name)

    if error or ticket_id is None:
        await _safe_edit_text(wait_msg,
            format_operation_error("создание заявки", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await _safe_edit_text(wait_msg,
        f"✅ Заявка <b>#{ticket_id}</b> создана!\n"
        f"<b>{_esc(name)}</b>\n\n"
        "Кому направить?",
        parse_mode="HTML",
        reply_markup=_express_assign_kb(ticket_id),
    )


@router.callback_query(F.data == "glpi:tnewx")
async def callback_ticket_new_express(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(TicketExpressFSM.waiting_for_name)
    # Send as NEW message so FSM reliably captures the next user text
    await callback.message.answer(  # type: ignore[union-attr]
        "<b>⚡ Экспресс-заявка</b>\n\n"
        "Введите название заявки:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="glpi:tickets")],
        ]),
    )


@router.message(TicketExpressFSM.waiting_for_name)
async def ticket_express_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 3:
        await message.answer("Название слишком короткое (мин. 3 символа). Введите заново:")
        return

    # Exit FSM immediately so further text isn't swallowed
    await state.set_state(None)
    wait_msg = await message.answer("Создаю заявку...")

    ticket_id, error = await _do_express_create(message.bot, message.from_user, name)

    if error or ticket_id is None:
        await _safe_edit_text(wait_msg,
            format_operation_error("создание заявки", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await _safe_edit_text(wait_msg,
        f"✅ Заявка <b>#{ticket_id}</b> создана!\n"
        f"<b>{_esc(name)}</b>\n\n"
        "Кому направить?",
        parse_mode="HTML",
        reply_markup=_express_assign_kb(ticket_id),
    )


@router.callback_query(F.data.regexp(r"^glpi:txall:(\d+)$"))
async def callback_ticket_express_all(callback: CallbackQuery) -> None:
    """Broadcast ticket to all + no specific assignee."""
    tid = int((callback.data or "").split(":")[2])
    await callback.answer("Отправлено всем")

    ticket, _ = await glpi.get_ticket(tid)
    title = ticket.get("name") if ticket else "(без названия)"

    await record_history(tid, "Направлена всем участникам")
    await log_user_action(
        callback.from_user.id, callback.from_user.full_name,
        "glpi_assign_all", f"ticket={tid}", True, None, None,
    )

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"📢 Заявка <b>#{tid}</b> — {_esc(title or '')}\n\n"
        "Отправлена всем участникам.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📄 Открыть заявку", callback_data=f"glpi:tviewid:{tid}")],
            [InlineKeyboardButton(text="← К заявкам", callback_data="glpi:tickets")],
        ]),
    )


@router.message(TicketCreateFSM.waiting_for_name)
async def ticket_create_name(message: Message, state: FSMContext) -> None:
    name = message.text or ""
    if len(name) < 3:
        await message.answer("Название слишком короткое. Введите заново:")
        return
    await state.update_data(ticket_name=name)
    await state.set_state(TicketCreateFSM.waiting_for_content)
    await message.answer(
        f"Название: <b>{_esc(name)}</b>\n\n"
        "Введите описание заявки:",
        parse_mode="HTML",
    )


@router.message(TicketCreateFSM.waiting_for_content)
async def ticket_create_content(message: Message, state: FSMContext) -> None:
    content = message.text or ""
    if len(content) < 5:
        await message.answer("Описание слишком короткое. Введите заново:")
        return
    await state.update_data(ticket_content=content)
    await state.set_state(TicketCreateFSM.waiting_for_priority)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🟢 Низкий", callback_data="glpi:tprio:2"),
            InlineKeyboardButton(text="🟡 Средний", callback_data="glpi:tprio:3"),
        ],
        [
            InlineKeyboardButton(text="🟠 Высокий", callback_data="glpi:tprio:4"),
            InlineKeyboardButton(text="🔴 Критический", callback_data="glpi:tprio:5"),
        ],
        [
            InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
        ],
    ])
    await message.answer("Выберите приоритет:", reply_markup=kb)


@router.callback_query(TicketCreateFSM.waiting_for_priority, F.data.regexp(r"^glpi:tprio:(\d)$"))
async def ticket_create_priority(callback: CallbackQuery, state: FSMContext) -> None:
    priority = int((callback.data or "").split(":")[2])
    await callback.answer()

    data = await state.get_data()
    name = data.get("ticket_name", "")
    content = data.get("ticket_content", "")

    wait_msg = await callback.message.answer("Создаю заявку...")  # type: ignore[union-attr]

    ticket_id, error = await glpi.create_ticket(name=name, content=content, priority=priority)
    await state.clear()

    if error or ticket_id is None:
        await _safe_edit_text(wait_msg, 
            format_operation_error("создание заявки", error or "Ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "glpi_create_ticket",
            f"name={name[:50]}",
            False,
            error or "Ошибка",
            None,
        )
        return

    await notify_admin_action(
        callback.bot, callback.from_user,
        "Создана заявка GLPI",
        f"ID: {ticket_id}, Название: {name}",
    )
    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_create_ticket",
        f"ticket={ticket_id} name={name[:50]}",
        True,
        None,
        None,
    )
    await record_history(ticket_id, "Создана заявка")
    await broadcast_new_ticket(
        callback.bot, ticket_id, name, content,
        PRIORITY_NAMES.get(priority, "Средний"),
    )

    h = _hash8(ticket_id)
    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    cache[h] = ticket_id
    await state.update_data(ticket_cache=cache)

    await _safe_edit_text(wait_msg, 
        f"✅ Заявка создана!\n\nID: <b>{ticket_id}</b>\nНазвание: {_esc(name)}\n\n"
        "Хотите назначить исполнителя?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🙋 Взять на себя", callback_data=f"glpi:tme:{h}")],
            [InlineKeyboardButton(text="👤 Назначить", callback_data=f"glpi:tassign:{h}:menu")],
            [InlineKeyboardButton(text="← К заявкам", callback_data="glpi:tickets")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ── Ticket Edit ──────────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:tedit:[a-f0-9]{8}$"))
async def callback_ticket_edit(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    await state.update_data(edit_ticket_id=tid, edit_ticket_hash=h)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📝 Название", callback_data="glpi:teditf:name"),
            InlineKeyboardButton(text="📄 Описание", callback_data="glpi:teditf:content"),
        ],
        [
            InlineKeyboardButton(text="📊 Статус", callback_data="glpi:teditf:status"),
            InlineKeyboardButton(text="⚡ Приоритет", callback_data="glpi:teditf:priority"),
        ],
        [
            InlineKeyboardButton(text="← Назад", callback_data=f"glpi:tview:{h}"),
        ],
        [
            InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
        ],
    ])

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>Редактирование заявки #{tid}</b>\n\n"
        "Выберите поле для редактирования:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^glpi:teditf:(name|content|status|priority)$"))
async def callback_ticket_edit_field(callback: CallbackQuery, state: FSMContext) -> None:
    field = (callback.data or "").split(":")[2]
    await callback.answer()

    await state.update_data(edit_field=field)

    if field == "status":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="Новая", callback_data="glpi:tsetv:1"),
                InlineKeyboardButton(text="В работе", callback_data="glpi:tsetv:2"),
            ],
            [
                InlineKeyboardButton(text="Ожидание", callback_data="glpi:tsetv:4"),
                InlineKeyboardButton(text="Решена", callback_data="glpi:tsetv:5"),
            ],
            [
                InlineKeyboardButton(text="Закрыта", callback_data="glpi:tsetv:6"),
            ],
            [
                InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
            ],
        ])
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Выберите новый статус:",
            reply_markup=kb,
        )
    elif field == "priority":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🟢 Низкий", callback_data="glpi:tsetv:2"),
                InlineKeyboardButton(text="🟡 Средний", callback_data="glpi:tsetv:3"),
            ],
            [
                InlineKeyboardButton(text="🟠 Высокий", callback_data="glpi:tsetv:4"),
                InlineKeyboardButton(text="🔴 Критический", callback_data="glpi:tsetv:5"),
            ],
            [
                InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
            ],
        ])
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Выберите новый приоритет:",
            reply_markup=kb,
        )
    else:
        await state.set_state(TicketEditFSM.waiting_for_value)
        field_name = "название" if field == "name" else "описание"
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"Введите новое {field_name}:",
        )


@router.callback_query(F.data.regexp(r"^glpi:tsetv:(\d+)$"))
async def callback_ticket_set_value(callback: CallbackQuery, state: FSMContext) -> None:
    value = int((callback.data or "").split(":")[2])
    await callback.answer()

    data = await state.get_data()
    tid = data.get("edit_ticket_id")
    field = data.get("edit_field")
    h = data.get("edit_ticket_hash", "")

    if not tid or not field:
        await callback.answer("Ошибка состояния.", show_alert=True)
        return

    wait_msg = await callback.message.answer("Обновляю...")  # type: ignore[union-attr]

    success, error = await glpi.update_ticket(tid, {field: value})

    if not success:
        await _safe_edit_text(wait_msg, 
            format_operation_error("обновление", error or "Ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "glpi_update_ticket",
            f"ticket={tid} field={field} value={value}",
            False,
            error or "Ошибка",
            None,
        )
        return

    await notify_admin_action(
        callback.bot, callback.from_user,
        "Изменена заявка GLPI",
        f"ID: {tid}, Поле: {field}, Значение: {value}",
    )
    await log_user_action(
        callback.from_user.id,
        callback.from_user.full_name,
        "glpi_update_ticket",
        f"ticket={tid} field={field} value={value}",
        True,
        None,
        None,
    )
    await record_history(tid, f"Изменено поле {field}: {value}")

    await _safe_edit_text(wait_msg, 
        f"✅ Заявка #{tid} обновлена!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К заявке", callback_data=f"glpi:tview:{h}")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


@router.message(TicketEditFSM.waiting_for_value)
async def ticket_edit_text_value(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    data = await state.get_data()
    tid = data.get("edit_ticket_id")
    field = data.get("edit_field")
    h = data.get("edit_ticket_hash", "")

    if not tid or not field:
        await message.answer("Ошибка состояния.")
        await state.clear()
        return

    wait_msg = await message.answer("Обновляю...")

    success, error = await glpi.update_ticket(tid, {field: value})
    await state.clear()

    if not success:
        await _safe_edit_text(wait_msg, 
            format_operation_error("обновление", error or "Ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "glpi_update_ticket",
            f"ticket={tid} field={field}",
            False,
            error or "Ошибка",
            None,
        )
        return

    await notify_admin_action(
        message.bot, message.from_user,
        "Изменена заявка GLPI",
        f"ID: {tid}, Поле: {field}",
    )
    await log_user_action(
        message.from_user.id,
        message.from_user.full_name,
        "glpi_update_ticket",
        f"ticket={tid} field={field}",
        True,
        None,
        None,
    )
    await record_history(tid, f"Изменено поле {field}")

    await _safe_edit_text(wait_msg, 
        f"✅ Заявка #{tid} обновлена!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К заявке", callback_data=f"glpi:tview:{h}")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ── Ticket Followup ──────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:tfollowup:[a-f0-9]{8}$"))
async def callback_ticket_followup(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    await state.update_data(followup_ticket_id=tid, followup_ticket_hash=h)
    await state.set_state(TicketFollowupFSM.waiting_for_content)

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>Комментарий к заявке #{tid}</b>\n\n"
        "Введите текст комментария:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data=f"glpi:tview:{h}")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


@router.message(TicketFollowupFSM.waiting_for_content)
async def ticket_followup_content(message: Message, state: FSMContext) -> None:
    content = message.text or ""
    data = await state.get_data()
    tid = data.get("followup_ticket_id")
    h = data.get("followup_ticket_hash", "")

    if not tid:
        await message.answer("Ошибка состояния.")
        await state.clear()
        return

    wait_msg = await message.answer("Добавляю комментарий...")

    success, error = await glpi.add_ticket_followup(tid, content)
    await state.clear()

    if not success:
        await _safe_edit_text(wait_msg, 
            format_operation_error("добавление комментария", error or "Ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "glpi_comment",
            f"ticket={tid}",
            False,
            error or "Ошибка",
            None,
        )
        return

    await notify_admin_action(
        message.bot, message.from_user,
        "Комментарий к заявке GLPI",
        f"ID: {tid}",
    )
    await log_user_action(
        message.from_user.id,
        message.from_user.full_name,
        "glpi_comment",
        f"ticket={tid}",
        True,
        None,
        None,
    )

    await record_history(tid, f"Комментарий: {content[:120]}")

    ticket, _ = await glpi.get_ticket(tid)
    title = ticket.get("name") if ticket else "(без названия)"
    actor = format_actor(
        message.from_user.username if message.from_user else None,
        message.from_user.full_name if message.from_user else None,
    )
    await announce_comment(message.bot, tid, title or "(без названия)", actor, content)

    await _safe_edit_text(wait_msg,
        f"\u2705 Комментарий добавлен к заявке #{tid}!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tview:{h}")],
            [InlineKeyboardButton(text="\u2190 GLPI", callback_data="glpi:menu")],
        ]),
    )


# ── Ticket Solve ────────────────────────────────────────────────


class SolveTemplateFSM(StatesGroup):
    waiting_for_template = State()


@router.callback_query(F.data == "glpi:tpl")
async def callback_glpi_template_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()

    # Template is configured in DM.
    if callback.message and callback.message.chat.type != "private":  # type: ignore[union-attr]
        await callback.answer("Шаблон настраивается только в личке.", show_alert=True)
        return

    await state.clear()
    tpl = await get_solve_template(callback.from_user.id)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить", callback_data="glpi:tpl:set")],
        [InlineKeyboardButton(text="♻️ Сбросить", callback_data="glpi:tpl:reset")],
        [InlineKeyboardButton(text="← Назад", callback_data="glpi:menu")],
        [InlineKeyboardButton(text="✕ Закрыть", callback_data="menu:close")],
    ])

    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        "<b>Шаблон решения</b>\n\n"
        "Этот текст будет подставляться при 'Завершить по шаблону'.\n\n"
        f"<b>Текущий шаблон:</b>\n{_esc(tpl)[:3500]}",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "glpi:tpl:set")
async def callback_glpi_template_set(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()

    if callback.message and callback.message.chat.type != "private":  # type: ignore[union-attr]
        await callback.answer("Шаблон настраивается только в личке.", show_alert=True)
        return

    await state.set_state(SolveTemplateFSM.waiting_for_template)
    await _safe_edit_text(callback.message,  # type: ignore[union-attr]
        "<b>Шаблон решения</b>\n\n"
        "Отправьте текст шаблона одним сообщением.\n"
        "Пустое сообщение не сохраняется.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="glpi:tpl")],
        ]),
    )


@router.callback_query(F.data == "glpi:tpl:reset")
async def callback_glpi_template_reset(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()

    if callback.message and callback.message.chat.type != "private":  # type: ignore[union-attr]
        await callback.answer("Шаблон настраивается только в личке.", show_alert=True)
        return

    await state.clear()
    await set_solve_template(callback.from_user.id, "")
    await callback.answer("Сброшено")
    await callback_glpi_template_menu(callback, state)


@router.message(SolveTemplateFSM.waiting_for_template)
async def message_glpi_template_save(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if len(text) < 3:
        await message.answer("Шаблон слишком короткий. Отправьте текст подлиннее:")
        return

    await set_solve_template(message.from_user.id, text)
    await state.clear()
    await message.answer("✅ Шаблон сохранен.")

    # Show menu again
    await message.answer(
        _greet_user_text(message.from_user) + GLPI_MENU_TEXT,
        parse_mode="HTML",
        reply_markup=build_glpi_menu_kb(),
    )


@router.callback_query(F.data.regexp(r"^glpi:tsolveid:(\d+)$"))
async def callback_ticket_solve_id(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:tsolveid:(\d+)$", callback.data or "")
    if not match:
        return
    tid = int(match.group(1))
    await callback.answer()

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    # Ensure hash-based callbacks keep working after state changes.
    h = _hash8(tid)
    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    cache[h] = tid
    await state.update_data(ticket_cache=cache)

    current_status = int(ticket.get("status", 1) or 1)
    if current_status in (5, 6):
        status_name = TICKET_STATUS.get(current_status, "?")
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"\u26a0\ufe0f Заявка <b>#{tid}</b> уже имеет статус: <b>{status_name}</b>.\n"
            "Завершение невозможно.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )
        return

    await state.update_data(solve_ticket_id=tid, solve_ticket_hash=h)
    await state.set_state(TicketSolveFSM.waiting_for_solution)

    name = ticket.get("name") or "Без названия"
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>\u2705 Завершение заявки #{tid}</b>\n"
        f"{_esc(name)}\n\n"
        "Введите описание решения или выберите шаблон:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⚡ Завершить по шаблону", callback_data=f"glpi:tsolve_tpl:{h}")],
            [InlineKeyboardButton(text="\u274c Отмена", callback_data=f"glpi:tviewid:{tid}")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^glpi:tsolve:[a-f0-9]{8}$"))
async def callback_ticket_solve(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    current_status = ticket.get("status", 1)
    if current_status in (5, 6):
        status_name = TICKET_STATUS.get(current_status, "?")
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"\u26a0\ufe0f Заявка <b>#{tid}</b> уже имеет статус: <b>{status_name}</b>.\n"
            "Завершение невозможно.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )
        return

    await state.update_data(solve_ticket_id=tid, solve_ticket_hash=h)
    await state.set_state(TicketSolveFSM.waiting_for_solution)

    name = ticket.get("name") or "Без названия"
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>\u2705 Завершение заявки #{tid}</b>\n"
        f"{_esc(name)}\n\n"
        "Введите описание решения или выберите шаблон:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⚡ Завершить по шаблону", callback_data=f"glpi:tsolve_tpl:{h}")],
            [InlineKeyboardButton(text="\u274c Отмена", callback_data=f"glpi:tviewid:{tid}")],
        ]),
    )


@router.callback_query(F.data.regexp(r"^glpi:tsolve_tpl:[a-f0-9]{8}$"))
async def callback_ticket_solve_template(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer("Завершаю…")

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)
    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await callback.answer("Ошибка загрузки заявки.", show_alert=True)
        return

    current_status = int(ticket.get("status", 1) or 1)
    if current_status in (5, 6):
        await callback.answer("Заявка уже решена/закрыта.", show_alert=True)
        return

    tpl = await get_solve_template(callback.from_user.id)

    wait_msg = await callback.message.answer("\u23f3 Завершаю заявку по шаблону...")  # type: ignore[union-attr]

    success, err = await glpi.update_ticket(tid, {"status": 5})
    if not success:
        await state.clear()
        await _safe_edit_text(wait_msg,
            format_operation_error(f"завершение заявки #{tid}", err or "Ошибка"),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\U0001f504 Повторить", callback_data=f"glpi:tsolveid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )
        return

    fu_ok, fu_err = await glpi.add_ticket_followup(tid, f"[Решение] {tpl}")
    await state.clear()

    if not fu_ok:
        await _safe_edit_text(wait_msg,
            f"\u26a0\ufe0f Заявка <b>#{tid}</b> переведена в статус <b>Решена</b>, "
            f"но комментарий не добавлен: {_esc(fu_err or 'Ошибка')}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\U0001f512 Закрыть (в архив)", callback_data=f"glpi:tcloseid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )
    else:
        await record_history(tid, "Завершена по шаблону")
        await _safe_edit_text(wait_msg,
            f"\u2705 Заявка <b>#{tid}</b> завершена по шаблону!\n\n"
            f"<b>Решение:</b> {_esc(tpl[:500])}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\U0001f512 Закрыть (в архив)", callback_data=f"glpi:tcloseid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )


@router.message(TicketSolveFSM.waiting_for_solution)
async def ticket_solve_content(message: Message, state: FSMContext) -> None:
    content = message.text or ""
    if len(content) < 3:
        await message.answer("Описание решения слишком короткое. Введите заново:")
        return

    data = await state.get_data()
    tid = data.get("solve_ticket_id")
    h = data.get("solve_ticket_hash", "")

    if not tid:
        await message.answer("Ошибка состояния.")
        await state.clear()
        return

    wait_msg = await message.answer("\u23f3 Завершаю заявку...")

    # Set status to "Решена" (5)
    success, error = await glpi.update_ticket(tid, {"status": 5})
    if not success:
        await state.clear()
        await _safe_edit_text(wait_msg,
            format_operation_error(f"завершение заявки #{tid}", error or "Ошибка"),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\U0001f504 Повторить", callback_data=f"glpi:tsolveid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "glpi_solve_ticket",
            f"ticket={tid}",
            False,
            error or "Ошибка",
            None,
        )
        return

    # Add followup with solution text
    fu_ok, fu_err = await glpi.add_ticket_followup(tid, f"[Решение] {content}")
    await state.clear()

    if not fu_ok:
        # Status was set but followup failed — warn but don't block
        await _safe_edit_text(wait_msg,
            f"\u26a0\ufe0f Заявка <b>#{tid}</b> переведена в статус <b>Решена</b>, "
            f"но комментарий не добавлен: {_esc(fu_err or 'Ошибка')}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\U0001f512 Закрыть (в архив)", callback_data=f"glpi:tcloseid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )
    else:
        await _safe_edit_text(wait_msg,
            f"\u2705 Заявка <b>#{tid}</b> завершена!\n\n"
            f"<b>Решение:</b> {_esc(content[:500])}",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tviewid:{tid}")],
                [InlineKeyboardButton(text="\U0001f512 Закрыть (в архив)", callback_data=f"glpi:tcloseid:{tid}")],
                [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            ]),
        )

    # Cancel reminders for this ticket
    assn = store.get(tid)
    if assn:
        assignee = assn.get("assignee", "")
        title = assn.get("title", "")
        await cancel_reminder(message.bot, tid, title, assignee)
        await cancel_reminder_dm(message.bot, tid, title, assignee)

    await record_history(tid, f"Решена: {content[:120]}")

    ticket, _ = await glpi.get_ticket(tid)
    title = ticket.get("name") if ticket else "(без названия)"
    actor = format_actor(
        message.from_user.username if message.from_user else None,
        message.from_user.full_name if message.from_user else None,
    )
    await announce_comment(message.bot, tid, title or "(без названия)", actor, f"[Решение] {content}")

    await notify_admin_action(
        message.bot, message.from_user,
        "Завершена заявка GLPI",
        f"ID: {tid}, Решение: {content[:100]}",
    )
    await log_user_action(
        message.from_user.id,
        message.from_user.full_name,
        "glpi_solve_ticket",
        f"ticket={tid}",
        True,
        None,
        None,
    )


# ── Ticket Watch ─────────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:twatch:[a-f0-9]{8}$"))
async def callback_ticket_watch(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    user = callback.from_user
    uid = user.id if user else 0
    uname = user.full_name if user else "?"

    watching = await is_watching(tid, uid)
    if watching:
        await remove_watcher(tid, uid)
        await callback.answer("Вы больше не наблюдаете за заявкой.", show_alert=True)
        await record_history(tid, f"Наблюдатель удалён: {uname}")
    else:
        await add_watcher(tid, uid, uname)
        await callback.answer("Вы наблюдаете за заявкой! Уведомления будут приходить в ЛС.", show_alert=True)
        await record_history(tid, f"Наблюдатель добавлен: {uname}")

    await log_user_action(
        uid, uname,
        "glpi_watch",
        f"ticket={tid} action={'unwatch' if watching else 'watch'}",
        True, None, None,
    )


# ── Ticket Delete ────────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:tdel:[a-f0-9]{8}$"))
async def callback_ticket_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    ticket, error = await glpi.get_ticket(tid)
    if error or ticket is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("заявка", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    name = ticket.get("name") or "Без названия"
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"\u26a0\ufe0f <b>Удаление заявки #{tid}</b>\n\n"
        f"<b>{_esc(name)}</b>\n\n"
        "Вы уверены? Это действие необратимо!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="\u2757 Да, удалить", callback_data=f"glpi:tdelok:{h}"),
                InlineKeyboardButton(text="\u274c Отмена", callback_data=f"glpi:tview:{h}"),
            ],
        ]),
    )


@router.callback_query(F.data.regexp(r"^glpi:tdelok:[a-f0-9]{8}$"))
async def callback_ticket_delete_execute(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("ticket_cache", {})
    tid = cache.get(h)

    if not tid:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    wait_msg = callback.message
    await _safe_edit_text(wait_msg,  # type: ignore[arg-type]
        "\u23f3 Удаляю заявку...",
    )

    success, error = await glpi.delete_ticket(tid)
    if not success:
        await _safe_edit_text(wait_msg,  # type: ignore[arg-type]
            format_operation_error(f"удаление заявки #{tid}", error or "Ошибка"),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="\U0001f504 Повторить", callback_data=f"glpi:tdel:{h}")],
                [InlineKeyboardButton(text="\u2190 К заявке", callback_data=f"glpi:tview:{h}")],
                [InlineKeyboardButton(text="\u2190 GLPI", callback_data="glpi:menu")],
            ]),
        )
        await log_user_action(
            callback.from_user.id, callback.from_user.full_name,
            "glpi_delete_ticket", f"ticket={tid}", False, error or "Ошибка", None,
        )
        return

    # Cancel reminders
    assn = store.get(tid)
    if assn:
        assignee = assn.get("assignee", "")
        title = assn.get("title", "")
        await cancel_reminder(callback.bot, tid, title, assignee)
        await cancel_reminder_dm(callback.bot, tid, title, assignee)

    # Notify watchers before removing them
    await notify_watchers(
        callback.bot, tid,
        f"\U0001f5d1 <b>Заявка #{tid}</b> была удалена.",
        exclude_user_id=callback.from_user.id,
    )
    await remove_all_watchers(tid)

    await record_history(tid, "Заявка удалена")
    await notify_admin_action(
        callback.bot, callback.from_user,
        "Удалена заявка GLPI",
        f"ID: {tid}",
    )
    await log_user_action(
        callback.from_user.id, callback.from_user.full_name,
        "glpi_delete_ticket", f"ticket={tid}", True, None, None,
    )

    await _safe_edit_text(wait_msg,  # type: ignore[arg-type]
        f"\U0001f5d1 Заявка <b>#{tid}</b> удалена.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="\u2190 К заявкам", callback_data="glpi:tickets")],
            [InlineKeyboardButton(text="\u2190 GLPI", callback_data="glpi:menu")],
        ]),
    )


# ═══════════════════════════════════════════════════════════════════
#  PROJECTS
# ═══════════════════════════════════════════════════════════════════


def _projects_menu_kb() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🎯 Активные проекты", callback_data="glpi:plist:active:0"),
        ],
        [
            InlineKeyboardButton(text="📁 Все проекты", callback_data="glpi:plist:all:0"),
        ],
        [
            InlineKeyboardButton(text="➕ Создать проект", callback_data="glpi:pnew"),
        ],
        [
            InlineKeyboardButton(text="← Назад", callback_data="glpi:menu"),
        ],
    ]
    return _with_main_menu(rows)


@router.callback_query(F.data == "glpi:projects")
async def callback_projects_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.clear()
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>GLPI — Проекты</b>\n\n"
        "Выберите действие:",
        parse_mode="HTML",
        reply_markup=_projects_menu_kb(),
    )


# ── Project List ─────────────────────────────────────────────────


def _build_projects_text(projects: list, page: int, filter_type: str = "all") -> str:
    total = len(projects)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = projects[start:end]

    filter_labels = {"active": "Активные", "all": "Все проекты"}
    filter_label = filter_labels.get(filter_type, "Проекты")
    header = f"{filter_label} — {total}, стр. {page + 1}/{total_pages}"

    lines = [f"<b>{header}</b>", ""]

    for i, p in enumerate(page_items, start=start + 1):
        name = (p.get("name") or "Без названия")[:50]
        percent = p.get("percent_done", 0)
        lines.append(f"  {i}. <b>{_esc(name)}</b> — {percent}%")

    if not page_items:
        lines.append("  (проекты не найдены)")

    return "\n".join(lines)


def _build_projects_kb(projects: list, page: int, filter_type: str = "all") -> InlineKeyboardMarkup:
    total = len(projects)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = projects[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    for p in page_items:
        pid = p.get("id", 0)
        name = (p.get("name") or "?")[:35]
        h = _hash8(pid)
        rows.append([InlineKeyboardButton(text=name, callback_data=f"glpi:pview:{h}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"glpi:plist:{filter_type}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"glpi:plist:{filter_type}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Назад", callback_data="glpi:projects")])
    return _with_main_menu(rows)


@router.callback_query(F.data.regexp(r"^glpi:plist:(active|all):(\d+)$"))
async def callback_project_list(callback: CallbackQuery, state: FSMContext) -> None:
    match = re.match(r"^glpi:plist:(active|all):(\d+)$", callback.data or "")
    if not match:
        return
    filter_type, page = match.group(1), int(match.group(2))
    await callback.answer()

    data = await state.get_data()
    projects = data.get("project_items", [])
    cached_filter = data.get("project_filter", "")

    if not projects or cached_filter != filter_type:
        projects, error = await glpi.get_projects(filter_type=filter_type, limit=50)
        if error or projects is None:
            await _safe_edit_text(callback.message,   # type: ignore[union-attr]
                format_operation_error("проекты", error or "Ошибка"),
                parse_mode="HTML",
            )
            return
        await _cache_items(state, projects, "project")
        await state.update_data(project_filter=filter_type)

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_projects_text(projects, page, filter_type),
        parse_mode="HTML",
        reply_markup=_build_projects_kb(projects, page, filter_type),
    )


# ── Project View ─────────────────────────────────────────────────


def _project_view_kb(h: str) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="✏️ Редактировать", callback_data=f"glpi:pedit:{h}"),
        ],
        [
            InlineKeyboardButton(text="← К списку", callback_data="glpi:plist:all:0"),
        ],
    ]
    return _with_main_menu(rows)


@router.callback_query(F.data.regexp(r"^glpi:pview:[a-f0-9]{8}$"))
async def callback_project_view(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("project_cache", {})
    pid = cache.get(h)

    if not pid:
        await callback.answer("Проект не найден в кэше.", show_alert=True)
        return

    project, error = await glpi.get_project(pid)
    if error or project is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("проект", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await state.update_data(current_project_id=pid)

    name = project.get("name") or "Без названия"
    content = _strip_html(project.get("content", ""))[:2000]
    percent = project.get("percent_done") or 0
    date = (project.get("date") or "")[:16]
    plan_start = (project.get("plan_start_date") or "")[:10]
    plan_end = (project.get("plan_end_date") or "")[:10]

    text = (
        f"<b>Проект #{pid}</b>\n\n"
        f"<b>{_esc(name)}</b>\n\n"
        f"Прогресс: {percent}%\n"
        f"Создан: {date}\n"
    )
    if plan_start or plan_end:
        text += f"Плановые даты: {plan_start} — {plan_end}\n"
    if content:
        text += f"\n<b>Описание:</b>\n{_esc(content)}"

    await notify_admin_action(
        callback.bot, callback.from_user,
        "Просмотр проекта GLPI",
        f"Проект: {name} (ID: {pid})",
    )

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        text[:4000],
        parse_mode="HTML",
        reply_markup=_project_view_kb(h),
    )


# ── Project Create ───────────────────────────────────────────────


@router.callback_query(F.data == "glpi:pnew")
async def callback_project_new(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(ProjectCreateFSM.waiting_for_name)
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>Создание проекта</b>\n\n"
        "Введите название проекта:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="glpi:projects")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


@router.message(ProjectCreateFSM.waiting_for_name)
async def project_create_name(message: Message, state: FSMContext) -> None:
    name = message.text or ""
    if len(name) < 3:
        await message.answer("Название слишком короткое. Введите заново:")
        return
    await state.update_data(project_name=name)
    await state.set_state(ProjectCreateFSM.waiting_for_content)
    await message.answer(
        f"Название: <b>{_esc(name)}</b>\n\n"
        "Введите описание проекта (или /skip для пропуска):",
        parse_mode="HTML",
    )


@router.message(ProjectCreateFSM.waiting_for_content)
async def project_create_content(message: Message, state: FSMContext) -> None:
    content = message.text or ""
    if content.lower() == "/skip":
        content = ""

    data = await state.get_data()
    name = data.get("project_name", "")

    wait_msg = await message.answer("Создаю проект...")

    project_id, error = await glpi.create_project(name=name, content=content)
    await state.clear()

    if error or project_id is None:
        await _safe_edit_text(wait_msg, 
            format_operation_error("создание проекта", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await notify_admin_action(
        message.bot, message.from_user,
        "Создан проект GLPI",
        f"ID: {project_id}, Название: {name}",
    )

    await _safe_edit_text(wait_msg, 
        f"✅ Проект создан!\n\nID: <b>{project_id}</b>\nНазвание: {_esc(name)}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К проектам", callback_data="glpi:projects")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ── Project Edit ─────────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:pedit:[a-f0-9]{8}$"))
async def callback_project_edit(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("project_cache", {})
    pid = cache.get(h)

    if not pid:
        await callback.answer("Проект не найден.", show_alert=True)
        return

    await state.update_data(edit_project_id=pid, edit_project_hash=h)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📝 Название", callback_data="glpi:peditf:name"),
            InlineKeyboardButton(text="📄 Описание", callback_data="glpi:peditf:content"),
        ],
        [
            InlineKeyboardButton(text="📊 Прогресс %", callback_data="glpi:peditf:percent_done"),
        ],
        [
            InlineKeyboardButton(text="← Назад", callback_data=f"glpi:pview:{h}"),
        ],
        [
            InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
        ],
    ])

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>Редактирование проекта #{pid}</b>\n\n"
        "Выберите поле для редактирования:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^glpi:peditf:(name|content|percent_done)$"))
async def callback_project_edit_field(callback: CallbackQuery, state: FSMContext) -> None:
    field = (callback.data or "").split(":")[2]
    await callback.answer()

    await state.update_data(edit_field=field)
    await state.set_state(ProjectEditFSM.waiting_for_value)

    field_names = {
        "name": "название",
        "content": "описание",
        "percent_done": "прогресс (0-100)",
    }

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Введите новое значение ({field_names.get(field, field)}):",
    )


@router.message(ProjectEditFSM.waiting_for_value)
async def project_edit_value(message: Message, state: FSMContext) -> None:
    value: Any = message.text or ""
    data = await state.get_data()
    pid = data.get("edit_project_id")
    field = data.get("edit_field")
    h = data.get("edit_project_hash", "")

    if not pid or not field:
        await message.answer("Ошибка состояния.")
        await state.clear()
        return

    if field == "percent_done":
        try:
            value = int(value)
            if not 0 <= value <= 100:
                raise ValueError()
        except ValueError:
            await message.answer("Введите число от 0 до 100:")
            return

    wait_msg = await message.answer("Обновляю...")

    success, error = await glpi.update_project(pid, {field: value})
    await state.clear()

    if not success:
        await _safe_edit_text(wait_msg, 
            format_operation_error("обновление", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await notify_admin_action(
        message.bot, message.from_user,
        "Изменён проект GLPI",
        f"ID: {pid}, Поле: {field}",
    )

    await _safe_edit_text(wait_msg, 
        f"✅ Проект #{pid} обновлён!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К проекту", callback_data=f"glpi:pview:{h}")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ═══════════════════════════════════════════════════════════════════
#  KNOWLEDGE BASE
# ═══════════════════════════════════════════════════════════════════


def _kb_menu_kb() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="📚 Все статьи", callback_data="glpi:kblist:0"),
        ],
        [
            InlineKeyboardButton(text="🔍 Поиск", callback_data="glpi:kbsearch"),
            InlineKeyboardButton(text="➕ Создать", callback_data="glpi:kbnew"),
        ],
        [
            InlineKeyboardButton(text="← Назад", callback_data="glpi:menu"),
        ],
    ]
    return _with_main_menu(rows)


@router.callback_query(F.data == "glpi:kb")
async def callback_kb_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.clear()
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>GLPI — База знаний</b>\n\n"
        "Выберите действие:",
        parse_mode="HTML",
        reply_markup=_kb_menu_kb(),
    )


# ── KB List ──────────────────────────────────────────────────────


def _build_kb_text(articles: list, page: int, query: str = "") -> str:
    total = len(articles)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = articles[start:end]

    if query:
        header = f"База знаний: '{_esc(query)}' ({total}, стр. {page + 1}/{total_pages})"
    else:
        header = f"База знаний — {total}, стр. {page + 1}/{total_pages}"

    lines = [f"<b>{header}</b>", ""]

    for i, a in enumerate(page_items, start=start + 1):
        name = (a.get("name") or "Без названия")[:50]
        date = (a.get("date") or "")[:10]
        views = a.get("views", 0)
        lines.append(f"  {i}. <b>{_esc(name)}</b>\n      {date} | 👁 {views}")

    if not page_items:
        lines.append("  (статьи не найдены)")

    return "\n".join(lines)


def _build_kb_kb(articles: list, page: int, query: str = "") -> InlineKeyboardMarkup:
    total = len(articles)
    total_pages = max(1, ceil(total / ITEMS_PER_PAGE))
    start = page * ITEMS_PER_PAGE
    end = start + ITEMS_PER_PAGE
    page_items = articles[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    for a in page_items:
        aid = a.get("id", 0)
        name = (a.get("name") or "?")[:35]
        h = _hash8(aid)
        rows.append([InlineKeyboardButton(text=name, callback_data=f"glpi:kbview:{h}")])

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        prefix = f"glpi:kbq:{query[:10]}" if query else "glpi:kblist"
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"{prefix}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"{prefix}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="← Назад", callback_data="glpi:kb")])
    return _with_main_menu(rows)


@router.callback_query(F.data.regexp(r"^glpi:kblist:(\d+)$"))
async def callback_kb_list(callback: CallbackQuery, state: FSMContext) -> None:
    page = int((callback.data or "").split(":")[2])
    await callback.answer()

    data = await state.get_data()
    articles = data.get("kb_items", [])

    if not articles:
        articles, error = await glpi.search_kb(limit=50)
        if error or articles is None:
            await _safe_edit_text(callback.message,   # type: ignore[union-attr]
                format_operation_error("база знаний", error or "Ошибка"),
                parse_mode="HTML",
            )
            return
        await _cache_items(state, articles, "kb")

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_kb_text(articles, page),
        parse_mode="HTML",
        reply_markup=_build_kb_kb(articles, page),
    )


# ── KB Search ────────────────────────────────────────────────────


class KBSearchFSM(StatesGroup):
    waiting_for_query = State()


@router.callback_query(F.data == "glpi:kbsearch")
async def callback_kb_search_start(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(KBSearchFSM.waiting_for_query)
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>Поиск в базе знаний</b>\n\n"
        "Введите поисковый запрос:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="glpi:kb")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


@router.message(KBSearchFSM.waiting_for_query)
async def kb_search_query(message: Message, state: FSMContext) -> None:
    query = message.text or ""
    if len(query) < 2:
        await message.answer("Запрос слишком короткий. Введите минимум 2 символа:")
        return

    wait_msg = await message.answer("Ищу...")

    articles, error = await glpi.search_kb(query=query, limit=50)
    await state.clear()

    if error or articles is None:
        await _safe_edit_text(wait_msg, 
            format_operation_error("поиск", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    if not articles:
        await _safe_edit_text(wait_msg, 
            f"Статьи по запросу '{_esc(query)}' не найдены.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="← К базе знаний", callback_data="glpi:kb")],
                [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
            ]),
        )
        return

    await _cache_items(state, articles, "kb")
    await state.update_data(kb_query=query)

    await _safe_edit_text(wait_msg, 
        _build_kb_text(articles, 0, query),
        parse_mode="HTML",
        reply_markup=_build_kb_kb(articles, 0, query),
    )


@router.callback_query(F.data.regexp(r"^glpi:kbq:.+:(\d+)$"))
async def callback_kb_search_page(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":")
    query = parts[2]
    page = int(parts[3])
    await callback.answer()

    data = await state.get_data()
    articles = data.get("kb_items", [])

    if not articles:
        articles, error = await glpi.search_kb(query=query, limit=50)
        if error or articles is None:
            await callback.answer("Ошибка загрузки.", show_alert=True)
            return
        await _cache_items(state, articles, "kb")

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_kb_text(articles, page, query),
        parse_mode="HTML",
        reply_markup=_build_kb_kb(articles, page, query),
    )


# ── KB View ──────────────────────────────────────────────────────


def _kb_view_kb(h: str) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="✏️ Редактировать", callback_data=f"glpi:kbedit:{h}"),
        ],
        [
            InlineKeyboardButton(text="← К списку", callback_data="glpi:kblist:0"),
        ],
    ]
    return _with_main_menu(rows)


@router.callback_query(F.data.regexp(r"^glpi:kbview:[a-f0-9]{8}$"))
async def callback_kb_view(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("kb_cache", {})
    aid = cache.get(h)

    if not aid:
        await callback.answer("Статья не найдена в кэше.", show_alert=True)
        return

    article, error = await glpi.get_kb_article(aid)
    if error or article is None:
        await _safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("статья", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await state.update_data(current_kb_id=aid)

    name = article.get("name") or "Без названия"
    answer = _strip_html(article.get("answer", ""))[:3000]
    date = (article.get("date") or "")[:10]
    date_mod = (article.get("date_mod") or "")[:10]
    views = article.get("view", 0)
    is_faq = article.get("is_faq", 0)

    text = (
        f"<b>{_esc(name)}</b>\n\n"
        f"Создана: {date} | Изменена: {date_mod}\n"
        f"Просмотров: {views}" + (" | FAQ" if is_faq else "") + "\n\n"
        f"{_esc(answer)}"
    )

    await notify_admin_action(
        callback.bot, callback.from_user,
        "Просмотр статьи GLPI",
        f"Статья: {name} (ID: {aid})",
    )

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        text[:4000],
        parse_mode="HTML",
        reply_markup=_kb_view_kb(h),
    )


# ── KB Create ────────────────────────────────────────────────────


@router.callback_query(F.data == "glpi:kbnew")
async def callback_kb_new(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(KBCreateFSM.waiting_for_name)
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        "<b>Создание статьи</b>\n\n"
        "Введите название статьи:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="glpi:kb")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


@router.message(KBCreateFSM.waiting_for_name)
async def kb_create_name(message: Message, state: FSMContext) -> None:
    name = message.text or ""
    if len(name) < 3:
        await message.answer("Название слишком короткое. Введите заново:")
        return
    await state.update_data(kb_name=name)
    await state.set_state(KBCreateFSM.waiting_for_content)
    await message.answer(
        f"Название: <b>{_esc(name)}</b>\n\n"
        "Введите содержание статьи:",
        parse_mode="HTML",
    )


@router.message(KBCreateFSM.waiting_for_content)
async def kb_create_content(message: Message, state: FSMContext) -> None:
    content = message.text or ""
    if len(content) < 10:
        await message.answer("Содержание слишком короткое. Введите заново:")
        return

    data = await state.get_data()
    name = data.get("kb_name", "")

    wait_msg = await message.answer("Создаю статью...")

    article_id, error = await glpi.create_kb_article(name=name, answer=content)
    await state.clear()

    if error or article_id is None:
        await _safe_edit_text(wait_msg, 
            format_operation_error("создание статьи", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await notify_admin_action(
        message.bot, message.from_user,
        "Создана статья GLPI",
        f"ID: {article_id}, Название: {name}",
    )

    await _safe_edit_text(wait_msg, 
        f"✅ Статья создана!\n\nID: <b>{article_id}</b>\nНазвание: {_esc(name)}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К базе знаний", callback_data="glpi:kb")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ── KB Edit ──────────────────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^glpi:kbedit:[a-f0-9]{8}$"))
async def callback_kb_edit(callback: CallbackQuery, state: FSMContext) -> None:
    h = (callback.data or "").split(":")[2]
    await callback.answer()

    data = await state.get_data()
    cache: dict[str, int] = data.get("kb_cache", {})
    aid = cache.get(h)

    if not aid:
        await callback.answer("Статья не найдена.", show_alert=True)
        return

    await state.update_data(edit_kb_id=aid, edit_kb_hash=h)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📝 Название", callback_data="glpi:kbeditf:name"),
            InlineKeyboardButton(text="📄 Содержание", callback_data="glpi:kbeditf:answer"),
        ],
        [
            InlineKeyboardButton(text="← Назад", callback_data=f"glpi:kbview:{h}"),
        ],
        [
            InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu"),
        ],
    ])

    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>Редактирование статьи #{aid}</b>\n\n"
        "Выберите поле для редактирования:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.regexp(r"^glpi:kbeditf:(name|answer)$"))
async def callback_kb_edit_field(callback: CallbackQuery, state: FSMContext) -> None:
    field = (callback.data or "").split(":")[2]
    await callback.answer()

    await state.update_data(edit_field=field)
    await state.set_state(KBEditFSM.waiting_for_value)

    field_name = "название" if field == "name" else "содержание"
    await _safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Введите новое {field_name}:",
    )


@router.message(KBEditFSM.waiting_for_value)
async def kb_edit_value(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    data = await state.get_data()
    aid = data.get("edit_kb_id")
    field = data.get("edit_field")
    h = data.get("edit_kb_hash", "")

    if not aid or not field:
        await message.answer("Ошибка состояния.")
        await state.clear()
        return

    wait_msg = await message.answer("Обновляю...")

    success, error = await glpi.update_kb_article(aid, {field: value})
    await state.clear()

    if not success:
        await _safe_edit_text(wait_msg, 
            format_operation_error("обновление", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    await notify_admin_action(
        message.bot, message.from_user,
        "Изменена статья GLPI",
        f"ID: {aid}, Поле: {field}",
    )

    await _safe_edit_text(wait_msg, 
        f"✅ Статья #{aid} обновлена!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К статье", callback_data=f"glpi:kbview:{h}")],
            [InlineKeyboardButton(text="← GLPI", callback_data="glpi:menu")],
        ]),
    )


# ── Backward compatibility: /kb redirects to /glpi kb ────────────


@router.message(Command("kb"))
async def cmd_kb_redirect(message: Message, state: FSMContext) -> None:
    """OWNER-only: open GLPI KB section (legacy /kb)."""
    user_id = message.from_user.id if message.from_user else 0
    if not settings.is_owner(user_id):
        await state.clear()
        await message.answer(
            GLPI_MENU_TEXT,
            parse_mode="HTML",
            reply_markup=build_glpi_menu_kb(),
        )
        return

    await state.clear()
    await message.answer(
        "<b>GLPI — База знаний</b>\n\n"
        "Выберите действие:",
        parse_mode="HTML",
        reply_markup=_kb_menu_kb(),
    )
