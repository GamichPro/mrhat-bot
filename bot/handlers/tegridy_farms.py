"""
Tegridy Farms — manage companion bots from Мистер Шляпа.

Provides status overview, start/stop/restart and per-bot management
commands for bots running on the same server.

Commands are dispatched by sending the command text to each bot's
CMD_CHAT_ID via Telegram API.  The target bot picks it up during
its own polling cycle and responds in its channel.
"""

from __future__ import annotations

import logging
from typing import Any

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from bot.services.ad_service import ADService
from bot.services.audit_notifier import notify_admin_action
from config.settings import settings
from bot.utils.helpers import _esc
from bot.utils.telegram import safe_edit_text

logger = logging.getLogger(__name__)

router = Router(name="tegridy_farms")

# ── Bot registry ─────────────────────────────────────────────────
# cmd_chat_id  — Telegram chat where the bot listens for commands
# commands     — whitelisted commands: {id, label, text}
#   text is sent as a message to cmd_chat_id

# Companion bot registry.
# Configure in your deployment — add bots that run on the same server.
# Each entry: name, dir (install path), script, cmd_chat_id/cmd_thread_id
# (Telegram chat where the bot listens), commands (whitelisted actions).
#
# Example:
# BOTS = {
#     "monitor": {
#         "name": "MonitorBot",
#         "dir": r"C:\Bots\MonitorBot",
#         "script": "bot.py",
#         "cmd_chat_id": -100123456789,
#         "cmd_thread_id": 12345,
#         "commands": [
#             {"id": "status", "label": "Status", "text": "/status"},
#         ],
#     },
# }
BOTS: dict[str, dict[str, Any]] = {}

# ── Helpers ──────────────────────────────────────────────────────

_STATUS_ICON = {"running": "[ON]", "stopped": "[OFF]"}
_ACTION_LABELS = {
    "start": "Запустить",
    "stop": "Остановить",
    "restart": "Перезапустить",
}


def _get_bot_command(bot_id: str, cmd_id: str) -> dict | None:
    """Look up a command definition from the whitelist. Returns None if not found."""
    cfg = BOTS.get(bot_id)
    if not cfg:
        return None
    for c in cfg.get("commands", []):
        if c["id"] == cmd_id:
            return c
    return None


# ── Show all bots status (entry point) ──────────────────────────

async def _fetch_all_statuses(ad: ADService) -> dict[str, dict]:
    """Fetch status for every registered bot in parallel."""
    tasks = {
        bot_id: ad.manage_bot(
            action="status",
            bot_name=cfg["name"],
            bot_dir=cfg["dir"],
            bot_script=cfg["script"],
        )
        for bot_id, cfg in BOTS.items()
    }
    results: dict[str, dict] = {}
    for bot_id, coro in tasks.items():
        result = await coro
        if result.success and result.data:
            results[bot_id] = result.data
        else:
            results[bot_id] = {
                "BotName": BOTS[bot_id]["name"],
                "Status": "unknown",
                "PID": 0,
                "Message": result.error or "?",
            }
    return results


def _build_farm_text(statuses: dict[str, dict]) -> str:
    lines = ["<b>Tegridy Farms</b>", ""]
    for bot_id, cfg in BOTS.items():
        st = statuses.get(bot_id, {})
        status = st.get("Status", "unknown")
        pid = st.get("PID", 0)
        icon = _STATUS_ICON.get(status, "[?]")
        pid_text = f"  PID {pid}" if pid else ""
        lines.append(f"  {icon} <b>{_esc(cfg['name'])}</b>{pid_text}")
    return "\n".join(lines)


def _build_farm_kb(statuses: dict[str, dict]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for bot_id, cfg in BOTS.items():
        st = statuses.get(bot_id, {})
        status = st.get("Status", "unknown")
        icon = _STATUS_ICON.get(status, "[?]")
        rows.append([
            InlineKeyboardButton(
                text=f"{icon} {cfg['name']}",
                callback_data=f"tgbot:{bot_id}",
            ),
        ])
    rows.append([InlineKeyboardButton(text="Обновить", callback_data="mact:tegridy")])
    rows.append([InlineKeyboardButton(text="<< Сисадминство", callback_data="menu:sysadmin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "mact:tegridy")
async def show_tegridy_farm(callback: CallbackQuery) -> None:
    """Show status of all managed bots."""
    await callback.answer()
    await safe_edit_text(callback.message, "Загрузка статусов...")  # type: ignore[union-attr]

    ad = ADService()
    statuses = await _fetch_all_statuses(ad)

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_farm_text(statuses),
        parse_mode="HTML",
        reply_markup=_build_farm_kb(statuses),
    )


# ── Per-bot actions menu ─────────────────────────────────────────


@router.callback_query(F.data.startswith("tgbot:"))
async def show_bot_actions(callback: CallbackQuery) -> None:
    """Show action buttons and command list for a specific bot."""
    bot_id = (callback.data or "").split(":", 1)[1]
    if bot_id not in BOTS:
        await callback.answer("Неизвестный бот.", show_alert=True)
        return
    await callback.answer()

    cfg = BOTS[bot_id]
    ad = ADService()
    result = await ad.manage_bot(
        action="status",
        bot_name=cfg["name"],
        bot_dir=cfg["dir"],
        bot_script=cfg["script"],
    )
    status = "unknown"
    pid = 0
    if result.success and result.data:
        status = result.data.get("Status", "unknown")
        pid = result.data.get("PID", 0)

    icon = _STATUS_ICON.get(status, "[?]")
    pid_text = f"\nPID: <code>{pid}</code>" if pid else ""
    text = (
        f"<b>{_esc(cfg['name'])}</b>\n"
        f"Статус: {icon} {status}{pid_text}"
    )

    rows: list[list[InlineKeyboardButton]] = []

    # Power actions
    if status == "stopped":
        rows.append([InlineKeyboardButton(
            text="Запустить",
            callback_data=f"tgbot_do:{bot_id}:start",
        )])
    elif status == "running":
        rows.append([
            InlineKeyboardButton(
                text="Остановить",
                callback_data=f"tgbot_ok:{bot_id}:stop",
            ),
            InlineKeyboardButton(
                text="Перезапустить",
                callback_data=f"tgbot_ok:{bot_id}:restart",
            ),
        ])
    else:
        rows.append([InlineKeyboardButton(
            text="Запустить",
            callback_data=f"tgbot_do:{bot_id}:start",
        )])

    # Command buttons
    commands = cfg.get("commands", [])
    if commands:
        cmd_row = [
            InlineKeyboardButton(
                text=cmd["label"],
                callback_data=f"tgcmd:{bot_id}:{cmd['id']}",
            )
            for cmd in commands
        ]
        rows.append(cmd_row)

    rows.append([InlineKeyboardButton(text="<< Tegridy Farms", callback_data="mact:tegridy")])
    rows.append([InlineKeyboardButton(text="<< Сисадминство", callback_data="menu:sysadmin")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


# ── Confirmation for dangerous actions ───────────────────────────


@router.callback_query(F.data.startswith("tgbot_ok:"))
async def confirm_bot_action(callback: CallbackQuery) -> None:
    """Ask for confirmation before stop/restart."""
    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Ошибка.", show_alert=True)
        return
    _, bot_id, action = parts
    if bot_id not in BOTS or action not in ("stop", "restart"):
        await callback.answer("Неизвестное действие.", show_alert=True)
        return
    await callback.answer()

    cfg = BOTS[bot_id]
    label = _ACTION_LABELS.get(action, action)

    text = (
        f"<b>{label} {_esc(cfg['name'])}?</b>\n\n"
        f"Подтвердите действие."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"Да, {label.lower()}", callback_data=f"tgbot_do:{bot_id}:{action}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"tgbot:{bot_id}"),
        ],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── Execute power action ─────────────────────────────────────────


@router.callback_query(F.data.startswith("tgbot_do:"))
async def execute_bot_action(callback: CallbackQuery) -> None:
    """Execute a bot management action."""
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer("Доступ запрещён. Только суперадмин.", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Ошибка.", show_alert=True)
        return
    _, bot_id, action = parts
    if bot_id not in BOTS or action not in ("start", "stop", "restart"):
        await callback.answer("Неизвестное действие.", show_alert=True)
        return
    await callback.answer()

    cfg = BOTS[bot_id]
    label = _ACTION_LABELS.get(action, action)

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"{label}: <b>{_esc(cfg['name'])}</b>...",
        parse_mode="HTML",
    )

    ad = ADService()
    result = await ad.manage_bot(
        action=action,
        bot_name=cfg["name"],
        bot_dir=cfg["dir"],
        bot_script=cfg["script"],
    )

    # Audit log
    user = callback.from_user
    if user:
        await notify_admin_action(
            callback.bot,  # type: ignore[arg-type]
            user,
            f"Tegridy Farms: {action}",
            f"Бот: {cfg['name']}",
        )

    if result.success and result.data:
        status = result.data.get("Status", "?")
        pid = result.data.get("PID", 0)
        msg = result.data.get("Message", "")
        icon = _STATUS_ICON.get(status, "[?]")
        pid_text = f"\nPID: <code>{pid}</code>" if pid else ""
        text = (
            f"<b>{_esc(cfg['name'])}</b>\n"
            f"Действие: {label}\n"
            f"Результат: {icon} {msg}{pid_text}"
        )
    else:
        text = (
            f"<b>{_esc(cfg['name'])}</b>\n"
            f"Действие: {label}\n"
            f"Ошибка: {_esc(result.error or 'Неизвестная ошибка')}"
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{cfg['name']}", callback_data=f"tgbot:{bot_id}")],
        [InlineKeyboardButton(text="<< Tegridy Farms", callback_data="mact:tegridy")],
        [InlineKeyboardButton(text="<< Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── Execute bot command (send to bot's CMD chat) ────────────────


@router.callback_query(F.data.startswith("tgcmd:"))
async def execute_bot_command(callback: CallbackQuery) -> None:
    """Send a whitelisted command to the target bot's command chat."""
    user_id = callback.from_user.id if callback.from_user else 0
    if not settings.is_superadmin(user_id):
        await callback.answer("Доступ запрещён. Только суперадмин.", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Ошибка.", show_alert=True)
        return
    _, bot_id, cmd_id = parts

    cmd_def = _get_bot_command(bot_id, cmd_id)
    if cmd_def is None:
        await callback.answer("Неизвестная команда.", show_alert=True)
        return
    await callback.answer()

    cfg = BOTS[bot_id]
    cmd_chat_id = cfg.get("cmd_chat_id")
    cmd_thread_id = cfg.get("cmd_thread_id")
    if not cmd_chat_id:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            f"<b>{_esc(cfg['name'])}</b>\n\n"
            f"cmd_chat_id не настроен для этого бота.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=f"{cfg['name']}", callback_data=f"tgbot:{bot_id}")],
            ]),
        )
        return

    # Send command to the bot's command chat/topic
    try:
        payload = {
            "chat_id": cmd_chat_id,
            "text": cmd_def["text"],
        }
        if cmd_thread_id is not None:
            payload["message_thread_id"] = cmd_thread_id
        await callback.bot.send_message(**payload)  # type: ignore[union-attr]
        sent_ok = True
    except Exception as e:
        logger.error("Failed to send command to %s (chat %s): %s", cfg["name"], cmd_chat_id, e)
        sent_ok = False
        err_msg = str(e)

    # Audit log
    user = callback.from_user
    if user:
        await notify_admin_action(
            callback.bot,  # type: ignore[arg-type]
            user,
            f"Tegridy Farms: {cmd_def['text']}",
            f"Бот: {cfg['name']}",
        )

    if sent_ok:
        text = (
            f"<b>{_esc(cfg['name'])}</b>\n\n"
            f"Команда <code>{_esc(cmd_def['text'])}</code> отправлена.\n"
            f"Ответ появится в канале бота."
        )
    else:
        text = (
            f"<b>{_esc(cfg['name'])}</b>\n\n"
            f"Не удалось отправить <code>{_esc(cmd_def['text'])}</code>\n"
            f"Ошибка: {_esc(err_msg)}"
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Повторить {cmd_def['label']}", callback_data=f"tgcmd:{bot_id}:{cmd_id}")],
        [InlineKeyboardButton(text=f"{cfg['name']}", callback_data=f"tgbot:{bot_id}")],
        [InlineKeyboardButton(text="<< Tegridy Farms", callback_data="mact:tegridy")],
        [InlineKeyboardButton(text="<< Сисадминство", callback_data="menu:sysadmin")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=kb,
    )
