"""
In-bot (game) assignments and reminders for GLPI tickets.

This does NOT change GLPI. It only posts to Tegridy Farms channel.
"""

from __future__ import annotations

import asyncio
import html
import random
import re
import time
from datetime import datetime
from typing import Dict, Optional

import aiosqlite
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, User

from config.settings import settings


class AssignmentStore:
    """In-memory assignments and reminder tasks."""

    def __init__(self) -> None:
        self._assignments: Dict[int, dict] = {}
        self._reminders: Dict[int, asyncio.Task] = {}
        self._dm_reminders: Dict[int, asyncio.Task] = {}

    def assign(
        self,
        ticket_id: int,
        assignee: str,
        title: str,
        set_by: str,
        assignee_user_id: int | None = None,
    ) -> None:
        handle = CHARACTER_HANDLES.get(assignee, "")
        self._assignments[ticket_id] = {
            "assignee": assignee,
            "assignee_handle": handle,
            "assignee_user_id": assignee_user_id or 0,
            "title": title,
            "set_by": set_by,
            "ts": time.time(),
        }

    def get(self, ticket_id: int) -> Optional[dict]:
        return self._assignments.get(ticket_id)

    def cancel_reminder(self, ticket_id: int) -> None:
        task = self._reminders.pop(ticket_id, None)
        if task and not task.done():
            task.cancel()

    def set_reminder_task(self, ticket_id: int, task: asyncio.Task) -> None:
        self.cancel_reminder(ticket_id)
        self._reminders[ticket_id] = task

    def cancel_dm_reminder(self, ticket_id: int) -> None:
        task = self._dm_reminders.pop(ticket_id, None)
        if task and not task.done():
            task.cancel()

    def set_dm_reminder_task(self, ticket_id: int, task: asyncio.Task) -> None:
        self.cancel_dm_reminder(ticket_id)
        self._dm_reminders[ticket_id] = task


store = AssignmentStore()


async def _ensure_db() -> None:
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS glpi_assignments (
                ticket_id INTEGER PRIMARY KEY,
                assignee TEXT,
                assignee_handle TEXT,
                assignee_user_id INTEGER,
                title TEXT,
                set_by TEXT,
                ts REAL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS glpi_reminders (
                ticket_id INTEGER,
                kind TEXT,
                interval_hours INTEGER,
                enabled INTEGER,
                title TEXT,
                assignee TEXT,
                updated_at TEXT,
                PRIMARY KEY (ticket_id, kind)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS glpi_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id INTEGER,
                ts TEXT,
                event TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS glpi_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS glpi_user_settings (
                user_id INTEGER,
                key TEXT,
                value TEXT,
                PRIMARY KEY (user_id, key)
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS glpi_watchers (
                ticket_id INTEGER,
                user_id INTEGER,
                user_name TEXT,
                PRIMARY KEY (ticket_id, user_id)
            )
            """
        )

        # Backward-compatible column migration
        cur = await db.execute("PRAGMA table_info(glpi_assignments)")
        cols = {r[1] for r in await cur.fetchall()}
        if "assignee_user_id" not in cols:
            await db.execute("ALTER TABLE glpi_assignments ADD COLUMN assignee_user_id INTEGER")

        await db.commit()


async def _persist_assignment(
    ticket_id: int,
    assignee: str,
    title: str,
    set_by: str,
    assignee_user_id: int | None = None,
) -> None:
    await _ensure_db()
    handle = CHARACTER_HANDLES.get(assignee, "")
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO glpi_assignments
                (ticket_id, assignee, assignee_handle, assignee_user_id, title, set_by, ts)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (ticket_id, assignee, handle, assignee_user_id, title, set_by, time.time()),
        )
        await db.commit()


async def _persist_reminder(
    ticket_id: int,
    kind: str,
    interval_hours: int | None,
    enabled: bool,
    title: str,
    assignee: str,
) -> None:
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO glpi_reminders
                (ticket_id, kind, interval_hours, enabled, title, assignee, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticket_id,
                kind,
                interval_hours or 0,
                1 if enabled else 0,
                title,
                assignee,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        await db.commit()


async def _record_history(ticket_id: int, event: str) -> None:
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            "INSERT INTO glpi_history (ticket_id, ts, event) VALUES (?, ?, ?)",
            (ticket_id, datetime.now().isoformat(timespec="seconds"), event),
        )
        await db.commit()


async def record_history(ticket_id: int, event: str) -> None:
    await _record_history(ticket_id, event)


async def persist_assignment(
    ticket_id: int,
    assignee: str,
    title: str,
    set_by: str,
    assignee_user_id: int | None = None,
) -> None:
    await _persist_assignment(ticket_id, assignee, title, set_by, assignee_user_id)


async def clear_assignment(ticket_id: int) -> None:
    """Remove assignment and reminders for a ticket (used for reopen)."""
    await _ensure_db()

    # Stop running reminders first.
    try:
        store.cancel_reminder(ticket_id)
        store.cancel_dm_reminder(ticket_id)
    except Exception:
        pass

    store._assignments.pop(ticket_id, None)

    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute("DELETE FROM glpi_assignments WHERE ticket_id = ?", (ticket_id,))
        await db.execute("DELETE FROM glpi_reminders WHERE ticket_id = ?", (ticket_id,))
        await db.commit()


_SOLVE_TEMPLATE_KEY = "solve_template"


async def get_solve_template(user_id: int) -> str:
    """Get user's solve template (returns default if not set)."""
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT value FROM glpi_user_settings WHERE user_id = ? AND key = ?",
            (int(user_id), _SOLVE_TEMPLATE_KEY),
        )
        row = await cur.fetchone()
        value = row["value"] if row and row["value"] is not None else ""

    value = (value or "").strip()
    if value:
        return value

    return "Работы выполнены. Проблема устранена. Рекомендовано наблюдение."


async def set_solve_template(user_id: int, value: str) -> None:
    """Set user's solve template (empty value resets to default)."""
    await _ensure_db()
    text = (value or "").strip()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        if not text:
            await db.execute(
                "DELETE FROM glpi_user_settings WHERE user_id = ? AND key = ?",
                (int(user_id), _SOLVE_TEMPLATE_KEY),
            )
        else:
            await db.execute(
                "INSERT OR REPLACE INTO glpi_user_settings (user_id, key, value) VALUES (?, ?, ?)",
                (int(user_id), _SOLVE_TEMPLATE_KEY, text),
            )
        await db.commit()


async def persist_reminder(
    ticket_id: int,
    kind: str,
    interval_hours: int | None,
    enabled: bool,
    title: str,
    assignee: str,
) -> None:
    await _persist_reminder(ticket_id, kind, interval_hours, enabled, title, assignee)


async def get_ticket_history(ticket_id: int, limit: int = 20) -> list[dict]:
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT ts, event
            FROM glpi_history
            WHERE ticket_id = ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            (ticket_id, limit),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def get_default_reminder() -> tuple[bool, int]:
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT value FROM glpi_settings WHERE key = 'default_reminder_hours'")
        row = await cur.fetchone()
        hours = int(row["value"]) if row and row["value"] else 6

        cur = await db.execute("SELECT value FROM glpi_settings WHERE key = 'default_reminder_enabled'")
        row = await cur.fetchone()
        enabled = True
        if row and row["value"] is not None:
            enabled = row["value"] == "1"

        return enabled, hours


async def set_default_reminder(enabled: bool, hours: int) -> None:
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            "INSERT OR REPLACE INTO glpi_settings (key, value) VALUES ('default_reminder_hours', ?)",
            (str(hours),),
        )
        await db.execute(
            "INSERT OR REPLACE INTO glpi_settings (key, value) VALUES ('default_reminder_enabled', ?)",
            ("1" if enabled else "0",),
        )
        await db.commit()


async def restore_persistent(bot: Bot) -> None:
    """Restore assignments and reminders from SQLite and re-schedule tasks."""
    await _ensure_db()

    async with aiosqlite.connect(settings.db.resolved_path) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT ticket_id, assignee, assignee_user_id, title, set_by, ts FROM glpi_assignments"
        )
        rows = await cur.fetchall()
        for r in rows:
            store._assignments[int(r["ticket_id"])] = {
                "assignee": r["assignee"],
                "assignee_handle": CHARACTER_HANDLES.get(r["assignee"], ""),
                "assignee_user_id": r["assignee_user_id"] or 0,
                "title": r["title"],
                "set_by": r["set_by"],
                "ts": float(r["ts"] or 0),
            }

        cur = await db.execute(
            """
            SELECT ticket_id, kind, interval_hours, enabled, title, assignee
            FROM glpi_reminders
            WHERE enabled = 1
            """
        )
        reminders = await cur.fetchall()

    for r in reminders:
        ticket_id = int(r["ticket_id"])
        kind = r["kind"]
        interval = int(r["interval_hours"] or 0)
        title = r["title"] or "(без названия)"
        assignee = r["assignee"] or "(не назначен)"
        if interval <= 0:
            continue
        assn = store.get(ticket_id) or {}
        assignee_id = assn.get("assignee_user_id") if assn else None
        if kind == "dm":
            await schedule_reminder_dm(
                bot, ticket_id, title, assignee, interval, persist=False, user_id=assignee_id or None
            )
        else:
            await schedule_reminder(bot, ticket_id, title, assignee, interval, persist=False)


# Map GLPI user display names to Telegram handles.
# Customize this for your team. Keys = display name in GLPI, values = @handle.
CHARACTER_HANDLES: dict[str, str] = {
    # "John Doe": "@johndoe",
    # "Jane Smith": "@janesmith",
}

# Optional: set Telegram user IDs for reliable DM delivery.
# Keys must match CHARACTER_HANDLES keys exactly.
CHARACTER_USER_IDS: dict[str, int] = {
    # "John Doe": 123456789,
    # "Jane Smith": 987654321,
}

HANDLE_TO_CHARACTER = {v.lstrip("@"): k for k, v in CHARACTER_HANDLES.items()}


def resolve_assignee(username: str | None, full_name: str | None) -> str:
    if username:
        char = HANDLE_TO_CHARACTER.get(username.lstrip("@"))
        if char:
            return char
        return username
    return full_name or "Unknown"


def format_character(name: str) -> str:
    handle = CHARACTER_HANDLES.get(name)
    if handle:
        return f"{name} ({handle})"
    return name


def format_actor(username: str | None, full_name: str | None) -> str:
    if username:
        char = HANDLE_TO_CHARACTER.get(username.lstrip("@"))
        if char:
            return f"{char} ({CHARACTER_HANDLES.get(char)})"
        return f"@{username}"
    return full_name or "Unknown"


def _esc(text: str) -> str:
    return html.escape(text or "")


def _strip_html(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def _ticket_link(ticket_id: int) -> str:
    base = settings.glpi.url.rstrip("/")
    return f"{base}/front/ticket.form.php?id={ticket_id}"


def _ticket_kb(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Открыть в боте", callback_data=f"glpi:tviewid:{ticket_id}")],
    ])


def _style_assignment(text: str) -> str:
    lines = text.split("\n")
    if lines:
        lines[0] = f"<b>{lines[0]}</b>"
    for i, line in enumerate(lines):
        if "Номер заявки" in line:
            lines[i] = f"<i>{line}</i>"
        if any(k in line for k in ["НАРЕКАЮ", "Нарекаю", "Исполнитель", "Кому", "Ответственный", "Назначен", "Назначение", "Дежурный"]):
            if "<b>" not in line:
                lines[i] = f"<b>{line}</b>"
    return "\n".join(lines)


IMAGE_URLS = [
    "https://southparkstudios.mtvnimages.com/shared/characters/alter-egos/mr-hat.png?height=200",
    "https://southparkstudios.mtvnimages.com/shared/characters/alter-egos/alter-ego-randy-hempfarmer.png?height=200",
    "https://southparkstudios.mtvnimages.com/shared/characters/non-human/towelie.png?height=200",
]

ASSIGNMENT_TEMPLATES = [
    "<b>ВНИМАНИЕ ПОСТУПИЛА ЗАЯВКА!</b>\n<i>Номер заявки — {ticket}</i>\n<b>НАРЕКАЮ</b> \"<b>{assignee}</b>\"",
    "🚨 Новая заявка прилетела!\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "📣 В эфире срочная заявка!\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "🎩 Мистер Шляпа сообщает:\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "🧯 Пожар не пожар, но заявка есть.\nНомер заявки — {ticket}\nДежурный: {assignee}",
    "⚡ Заявка активирована.\nНомер заявки — {ticket}\nОтветственный: {assignee}",
    "📮 Почта принесла:\nНомер заявки — {ticket}\nНазначен: {assignee}",
    "🔔 Тикет‑гонг!\nНомер заявки — {ticket}\nКому: {assignee}",
    "🛰️ С орбиты видно: новая заявка.\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "🧪 Эксперимент «Стабильность» начат.\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "🧰 Инструменты на стол!\nНомер заявки — {ticket}\nНазначение: {assignee}",
    "🧭 Навигатор показывает: заявка.\nНомер заявки — {ticket}\nОтветственный: {assignee}",
    "🧃 Заявка свежая, почти охлаждённая.\nНомер заявки — {ticket}\nКому: {assignee}",
    "🧩 Новый пазл в работе.\nНомер заявки — {ticket}\nСобирает: {assignee}",
    "🧨 Аккуратно, вход: заявка.\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "🪄 Магия ИТ:\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "🧱 Кирпичик к стене стабильности.\nНомер заявки — {ticket}\nКладёт: {assignee}",
    "🛠️ Открываю мастерскую.\nНомер заявки — {ticket}\nМастер: {assignee}",
    "🕵️ Дело открыто.\nНомер заявки — {ticket}\nДетектив: {assignee}",
    "🧬 Жизнь тикета началась.\nНомер заявки — {ticket}\nОпекун: {assignee}",
    "🎯 Прилетело прямо в цель.\nНомер заявки — {ticket}\nНазначен: {assignee}",
    "📦 Доставка: заявка.\nНомер заявки — {ticket}\nПолучатель: {assignee}",
    "📡 Принято по рации.\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "🧊 Холодная заявка, горячие руки.\nНомер заявки — {ticket}\nРуки: {assignee}",
    "🛎️ Заявка на ресепшене.\nНомер заявки — {ticket}\nКто забирает: {assignee}",
    "🎬 Сцена 1, дубль 1: заявка.\nНомер заявки — {ticket}\nАктёр: {assignee}",
    "📘 Вписано в хроники.\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "🎛️ Ручка повернулась.\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "🧷 Закрепляем в работе.\nНомер заявки — {ticket}\nЗакреплён: {assignee}",
    "🧨 Тикет‑фейерверк!\nНомер заявки — {ticket}\nНазначение: {assignee}",
    "🪓 Рубка задач началась.\nНомер заявки — {ticket}\nРубит: {assignee}",
    "📍 Метка поставлена.\nНомер заявки — {ticket}\nОтветственный: {assignee}",
    "🗂️ Папка открыта.\nНомер заявки — {ticket}\nКуратор: {assignee}",
    "🧼 Чистка инцидентов началась.\nНомер заявки — {ticket}\nЧистит: {assignee}",
    "🧯 Тушим, но с юмором.\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "📎 Скрепляем действие.\nНомер заявки — {ticket}\nКому: {assignee}",
    "🎺 Фанфары: новая заявка.\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "🧵 Нить работ начинается.\nНомер заявки — {ticket}\nТкач: {assignee}",
    "🛡️ Щит поднят.\nНомер заявки — {ticket}\nСтраж: {assignee}",
    "🧀 Сырная метафора: заявка созрела.\nНомер заявки — {ticket}\nПробует: {assignee}",
    "🧭 Компас показал путь.\nНомер заявки — {ticket}\nПроводник: {assignee}",
    "🎈 Заявка всплыла.\nНомер заявки — {ticket}\nЛовит: {assignee}",
    "🧯 Режим реагирования включён.\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
    "📢 Громко и чётко: новая заявка.\nНомер заявки — {ticket}\nНазначен: {assignee}",
    "🧠 Мозговой штурм начинается.\nНомер заявки — {ticket}\nМозг: {assignee}",
    "🎒 Рюкзак задач пополнился.\nНомер заявки — {ticket}\nНосит: {assignee}",
    "🪄 Волшебная палочка активирована.\nНомер заявки — {ticket}\nВолшебник: {assignee}",
    "🧪 Лаборатория принимает.\nНомер заявки — {ticket}\nЛаборант: {assignee}",
    "🛰️ Сигнал из космоса: заявка.\nНомер заявки — {ticket}\nКому: {assignee}",
    "📍 Зафиксировано.\nНомер заявки — {ticket}\nНарекаю: {assignee}",
    "🧩 Пазл нашёл владельца.\nНомер заявки — {ticket}\nСобирает: {assignee}",
    "🧯 Тревога отменяется, но заявка есть.\nНомер заявки — {ticket}\nИсполнитель: {assignee}",
]


async def _send_channel(
    bot: Bot,
    text: str,
    photo_url: str | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    # Hard policy: Mr. Hat must not post to any group/channel chats.
    # All interactions are limited to DMs with personas + the pinned dashboard message edits.
    return

    if photo_url:
        try:
            await bot.send_photo(
                channel_id,
                photo=photo_url,
                caption=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            return
        except Exception:
            # Fallback to text
            pass

    await bot.send_message(channel_id, text, parse_mode="HTML", reply_markup=reply_markup)


async def _send_dm(
    bot: Bot,
    handle: str,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    *,
    user_id: int | None = None,
) -> None:
    if user_id:
        try:
            await bot.send_message(user_id, text, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception:
            pass

    if not handle:
        return

    target = handle if handle.startswith("@") else f"@{handle}"
    try:
        await bot.send_message(target, text, parse_mode="HTML", reply_markup=reply_markup)
    except Exception:
        # Bot can DM only if user started the bot; ignore failures
        return


def _assignee_handle(name: str) -> str:
    return CHARACTER_HANDLES.get(name, "")


def _assignee_user_id(name: str) -> int:
    return CHARACTER_USER_IDS.get(name, 0)


def get_assignee_user_id(name: str) -> int:
    return _assignee_user_id(name)


def _dm_reminder_kb(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⏰ 2ч", callback_data=f"glpi:tremdm:{ticket_id}:2h"),
            InlineKeyboardButton(text="⏰ 6ч", callback_data=f"glpi:tremdm:{ticket_id}:6h"),
            InlineKeyboardButton(text="⏰ 24ч", callback_data=f"glpi:tremdm:{ticket_id}:24h"),
        ],
        [
            InlineKeyboardButton(text="🛑 Выключить", callback_data=f"glpi:tremdm:{ticket_id}:off"),
            InlineKeyboardButton(text="✅ Принять", callback_data=f"glpi:taccept:{ticket_id}"),
        ],
    ])


# ═══════════════════════════════════════════════════════════════
#  Watchers
# ═══════════════════════════════════════════════════════════════


async def add_watcher(ticket_id: int, user_id: int, user_name: str) -> bool:
    """Add a watcher to a ticket. Returns True if newly added."""
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        try:
            await db.execute(
                "INSERT OR IGNORE INTO glpi_watchers (ticket_id, user_id, user_name) VALUES (?, ?, ?)",
                (ticket_id, user_id, user_name),
            )
            await db.commit()
            return db.total_changes > 0
        except Exception:
            return False


async def remove_watcher(ticket_id: int, user_id: int) -> bool:
    """Remove a watcher from a ticket."""
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute(
            "DELETE FROM glpi_watchers WHERE ticket_id = ? AND user_id = ?",
            (ticket_id, user_id),
        )
        await db.commit()
        return db.total_changes > 0


async def is_watching(ticket_id: int, user_id: int) -> bool:
    """Check if a user watches a ticket."""
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        cur = await db.execute(
            "SELECT 1 FROM glpi_watchers WHERE ticket_id = ? AND user_id = ?",
            (ticket_id, user_id),
        )
        return await cur.fetchone() is not None


async def get_watchers(ticket_id: int) -> list[tuple[int, str]]:
    """Return list of (user_id, user_name) watching a ticket."""
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        cur = await db.execute(
            "SELECT user_id, user_name FROM glpi_watchers WHERE ticket_id = ?",
            (ticket_id,),
        )
        return [(r[0], r[1]) for r in await cur.fetchall()]


async def remove_all_watchers(ticket_id: int) -> None:
    """Remove all watchers for a ticket (e.g. on delete)."""
    await _ensure_db()
    async with aiosqlite.connect(settings.db.resolved_path) as db:
        await db.execute("DELETE FROM glpi_watchers WHERE ticket_id = ?", (ticket_id,))
        await db.commit()


async def notify_watchers(
    bot: Bot,
    ticket_id: int,
    text: str,
    *,
    exclude_user_id: int | None = None,
) -> None:
    """Send a DM notification to all watchers of a ticket (except excluded)."""
    watchers = await get_watchers(ticket_id)
    for uid, _name in watchers:
        if uid == exclude_user_id:
            continue
        try:
            await bot.send_message(uid, text, parse_mode="HTML")
        except Exception:
            pass


BROADCAST_TEMPLATES = [
    "🎩 <b>Мистер Шляпа сообщает: новая заявка!</b>",
    "📣 <b>Внимание! Прилетела заявка!</b>",
    "🔔 <b>Новая заявка в системе!</b>",
    "🚨 <b>Тикет-гонг! Новая заявка!</b>",
    "📮 <b>Почта принесла: новая заявка!</b>",
    "⚡ <b>Молния: заявка активирована!</b>",
]


async def broadcast_new_ticket(
    bot: Bot,
    ticket_id: int,
    title: str,
    description: str,
    priority_name: str,
) -> None:
    """Send new ticket notification to all team members via DM."""
    desc = _strip_html(description)
    if desc:
        desc = _esc(desc[:400])
    else:
        desc = "(без описания)"

    header = random.choice(BROADCAST_TEMPLATES)
    text = (
        f"{header}\n\n"
        f"<b>#{ticket_id}</b> — {_esc(title)}\n"
        f"Приоритет: <b>{_esc(priority_name)}</b>\n\n"
        f"Описание: {desc}\n\n"
        f"<a href=\"{_ticket_link(ticket_id)}\">Открыть в GLPI</a>"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🙋 Взять на себя", callback_data=f"glpi:tgrab:{ticket_id}"),
            InlineKeyboardButton(text="👀 Наблюдать", callback_data=f"glpi:twatchid:{ticket_id}"),
        ],
        [
            InlineKeyboardButton(text="🚫 Не интересно", callback_data="glpi:tdismiss"),
        ],
    ])

    for uid in CHARACTER_USER_IDS.values():
        try:
            await bot.send_message(uid, text, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


async def announce_assignment(
    bot: Bot,
    ticket_id: int,
    title: str,
    description: str,
    assignee: str,
    set_by: str,
) -> None:
    template = random.choice(ASSIGNMENT_TEMPLATES)
    text = template.format(
        ticket=f"{ticket_id} — {_esc(title)}",
        assignee=format_character(assignee),
    )
    desc = _strip_html(description)
    if desc:
        text += f"\n<i>Описание:</i> {_esc(desc[:300])}"
    text += f"\n<a href=\"{_ticket_link(ticket_id)}\">Открыть заявку</a>"
    text = _style_assignment(text)
    photo_url = random.choice(IMAGE_URLS) if IMAGE_URLS else None
    await _send_channel(bot, text, photo_url=photo_url, reply_markup=_ticket_kb(ticket_id))
    await notify_watchers(
        bot, ticket_id,
        f"\U0001f514 <b>Заявка #{ticket_id}</b> — {_esc(title)}\n"
        f"Назначен исполнитель: <b>{_esc(assignee)}</b>",
    )


async def notify_assignee_dm(
    bot: Bot,
    ticket_id: int,
    title: str,
    description: str,
    assignee: str,
    *,
    user_id: int | None = None,
) -> None:
    handle = _assignee_handle(assignee)
    assignee_id = user_id or _assignee_user_id(assignee)

    if not handle and not assignee_id:
        return

    desc = _strip_html(description)
    if desc:
        desc = _esc(desc[:400])
    else:
        desc = "(без описания)"

    text = (
        "<b>🎫 Вам назначена заявка</b>\n"
        f"<b>#{ticket_id}</b> — {_esc(title)}\n"
        f"Описание: {desc}\n"
        "Пожалуйста, примите заявку и при необходимости включите напоминания."
    )

    await _send_dm(
        bot,
        handle,
        text,
        reply_markup=_dm_reminder_kb(ticket_id),
        user_id=assignee_id,
    )


async def announce_reminder_dm(
    bot: Bot,
    ticket_id: int,
    title: str,
    assignee: str,
    interval_hours: int,
    *,
    user_id: int | None = None,
) -> None:
    handle = _assignee_handle(assignee)
    assignee_id = user_id or _assignee_user_id(assignee)
    if not handle and not assignee_id:
        return

    text = (
        "<b>⏰ Напоминание</b>\n"
        f"Заявка: <b>#{ticket_id} — {_esc(title)}</b>\n"
        f"Интервал: каждые {interval_hours} ч"
    )
    await _send_dm(
        bot,
        handle,
        text,
        reply_markup=_dm_reminder_kb(ticket_id),
        user_id=assignee_id,
    )


async def announce_reminder(bot: Bot, ticket_id: int, title: str, assignee: str, interval_hours: int) -> None:
    text = (
        "<b>⏰ Напоминание</b>\n"
        f"<i>Заявка: #{ticket_id} — {_esc(title)}</i>\n"
        f"Исполнитель: <b>{format_character(assignee)}</b>\n"
        f"<i>Интервал: каждые {interval_hours} ч</i>"
    )
    await _send_channel(bot, text)


async def schedule_reminder(
    bot: Bot,
    ticket_id: int,
    title: str,
    assignee: str,
    interval_hours: int,
    *,
    persist: bool = True,
) -> None:
    """Schedule repeating reminder for a ticket (replaces any existing)."""
    store.cancel_reminder(ticket_id)

    if persist:
        await _persist_reminder(ticket_id, "channel", interval_hours, True, title, assignee)
        await _record_history(ticket_id, f"Напоминание (канал): каждые {interval_hours} ч")

    async def _runner() -> None:
        while True:
            await asyncio.sleep(interval_hours * 3600)
            await announce_reminder(bot, ticket_id, title, assignee, interval_hours)

    task = asyncio.create_task(_runner())
    store.set_reminder_task(ticket_id, task)


async def schedule_reminder_dm(
    bot: Bot,
    ticket_id: int,
    title: str,
    assignee: str,
    interval_hours: int,
    *,
    persist: bool = True,
    user_id: int | None = None,
) -> None:
    """Schedule repeating reminder in DM (replaces any existing)."""
    store.cancel_dm_reminder(ticket_id)

    if persist:
        await _persist_reminder(ticket_id, "dm", interval_hours, True, title, assignee)
        await _record_history(ticket_id, f"Напоминание (личка): каждые {interval_hours} ч")

    async def _runner() -> None:
        while True:
            await asyncio.sleep(interval_hours * 3600)
            await announce_reminder_dm(
                bot, ticket_id, title, assignee, interval_hours, user_id=user_id
            )

    task = asyncio.create_task(_runner())
    store.set_dm_reminder_task(ticket_id, task)


async def cancel_reminder(bot: Bot, ticket_id: int, title: str, assignee: str) -> None:
    store.cancel_reminder(ticket_id)
    await _persist_reminder(ticket_id, "channel", None, False, title, assignee)
    await _record_history(ticket_id, "Напоминание (канал): выключено")

    text = (
        "<b>🛑 Напоминание отключено</b>\n"
        f"<i>Заявка: #{ticket_id} — {_esc(title)}</i>\n"
        f"Исполнитель: <b>{format_character(assignee)}</b>"
    )
    await _send_channel(bot, text)


async def cancel_reminder_dm(bot: Bot, ticket_id: int, title: str, assignee: str) -> None:
    store.cancel_dm_reminder(ticket_id)
    await _persist_reminder(ticket_id, "dm", None, False, title, assignee)
    await _record_history(ticket_id, "Напоминание (личка): выключено")

    handle = _assignee_handle(assignee)
    if not handle:
        return

    text = (
        "<b>🛑 Напоминание отключено</b>\n"
        f"Заявка: <b>#{ticket_id} — {_esc(title)}</b>"
    )
    await _send_dm(bot, handle, text, reply_markup=_dm_reminder_kb(ticket_id))


COMMENT_TEMPLATES = [
    "<b>💬 Новый комментарий</b>\n<i>{ticket}</i>\nАвтор: <b>{actor}</b>\nКомментарий: <i>{comment}</i>",
    "<b>📝 Комментарий к заявке</b>\n<i>{ticket}</i>\nАвтор: <b>{actor}</b>\nКомментарий: <i>{comment}</i>",
    "<b>🧠 Пояснение по заявке</b>\n<i>{ticket}</i>\nАвтор: <b>{actor}</b>\nКомментарий: <i>{comment}</i>",
    "<b>📣 Комментарий прилетел</b>\n<i>{ticket}</i>\nАвтор: <b>{actor}</b>\nКомментарий: <i>{comment}</i>",
    "<b>🎩 Мистер Шляпа передает</b>\n<i>{ticket}</i>\nАвтор: <b>{actor}</b>\nКомментарий: <i>{comment}</i>",
]

STATUS_TEMPLATES = [
    "<b>📊 Статус заявки</b>\n<i>{ticket}</i>\nСтатус: <b>{status}</b>\nОткрыта: <b>{age}</b>\nИсполнитель: <b>{assignee}</b>\n<i>Мистер Шляпа: почему исполнитель всё ещё не реагирует?</i>\nОписание: {description}",
    "<b>⏳ Заявка висит</b>\n<i>{ticket}</i>\nСтатус: <b>{status}</b>\nОткрыта: <b>{age}</b>\nИсполнитель: <b>{assignee}</b>\n<i>Мистер Шляпа осуждает: реакции нет.</i>\nОписание: {description}",
    "<b>🧾 Проверка статуса</b>\n<i>{ticket}</i>\nСтатус: <b>{status}</b>\nОткрыта: <b>{age}</b>\nИсполнитель: <b>{assignee}</b>\n<i>Мистер Шляпа: время идёт, реакции нет.</i>\nОписание: {description}",
]


async def announce_comment(bot: Bot, ticket_id: int, title: str, actor: str, comment: str) -> None:
    template = random.choice(COMMENT_TEMPLATES)
    safe_comment = _esc(comment)[:800]
    text = template.format(ticket=f"#{ticket_id} — {_esc(title)}", actor=_esc(actor), comment=safe_comment)
    text += f"\n<a href=\"{_ticket_link(ticket_id)}\">Открыть заявку</a>"
    photo_url = random.choice(IMAGE_URLS) if IMAGE_URLS else None
    await _send_channel(bot, text, photo_url=photo_url, reply_markup=_ticket_kb(ticket_id))
    await notify_watchers(
        bot, ticket_id,
        f"\U0001f514 <b>Заявка #{ticket_id}</b> — {_esc(title)}\n"
        f"\U0001f4ac Комментарий от <b>{_esc(actor)}</b>:\n{safe_comment[:300]}",
    )


async def announce_status(
    bot: Bot,
    ticket_id: int,
    title: str,
    status: str,
    age: str,
    assignee: str,
    description: str,
) -> None:
    template = random.choice(STATUS_TEMPLATES)
    desc = _strip_html(description)
    if desc:
        desc = _esc(desc[:600])
    else:
        desc = "(без описания)"
    text = template.format(
        ticket=f"#{ticket_id} — {_esc(title)}",
        status=_esc(status),
        age=_esc(age),
        assignee=format_character(assignee),
        description=desc,
    )
    text += f"\n<a href=\"{_ticket_link(ticket_id)}\">Открыть заявку</a>"
    photo_url = random.choice(IMAGE_URLS) if IMAGE_URLS else None
    await _send_channel(bot, text, photo_url=photo_url, reply_markup=_ticket_kb(ticket_id))
    await notify_watchers(
        bot, ticket_id,
        f"\U0001f514 <b>Заявка #{ticket_id}</b> — {_esc(title)}\n"
        f"\U0001f4ca Статус: <b>{_esc(status)}</b> | Открыта: {_esc(age)}",
    )


async def announce_accept(bot: Bot, ticket_id: int, title: str, assignee: str) -> None:
    text = (
        "<b>\u2705 Заявка принята</b>\n"
        f"<i>#{ticket_id} — {_esc(title)}</i>\n"
        f"Исполнитель: <b>{format_character(assignee)}</b>"
    )
    text += f"\n<a href=\"{_ticket_link(ticket_id)}\">Открыть заявку</a>"
    photo_url = random.choice(IMAGE_URLS) if IMAGE_URLS else None
    await _send_channel(bot, text, photo_url=photo_url, reply_markup=_ticket_kb(ticket_id))
    await notify_watchers(
        bot, ticket_id,
        f"\U0001f514 <b>Заявка #{ticket_id}</b> — {_esc(title)}\n"
        f"\u2705 Принята исполнителем: <b>{_esc(assignee)}</b>",
    )
