"""
User management handlers.

Commands:
    /userinfo <login>    - show AD user details
    /adduser             - create user (multi-step FSM dialog)
    /resetpw <login>     - reset password (with confirmation)
    /disableuser <login> - disable account (with confirmation)
    /enableuser <login>  - enable account
    /unlockuser <login>  - unlock locked-out account
"""

from __future__ import annotations

import hashlib

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config.settings import DOMAINS, settings
from bot.services.ad_service import ADService
from bot.services.audit_log import get_user_history, log_user_action
from bot.services.audit_notifier import notify_admin_action
from bot.services.favorites import (
    add_favorite,
    get_favorites,
    is_favorite,
    remove_favorite,
)
from bot.utils.helpers import (
    _esc,
    format_operation_error,
    format_operation_success,
    format_user_info,
    require_domain,
    resolve_domains,
    validate_username,
    validate_email,
    validate_ou_path,
    validate_group_name,
)
from bot.utils.telegram import safe_edit_text
from bot.utils.callback_parser import ParsedCallback, with_parsed_callback
from bot.constants import CallbackAction

router = Router(name="user_management")

ad = ADService()


# ═══════════════════════════════════════════════════════════════════
#  FSM states for /adduser
# ═══════════════════════════════════════════════════════════════════


class CreateUserFSM(StatesGroup):
    first_name = State()
    last_name = State()
    username = State()
    email = State()
    ou_path = State()
    confirm = State()


class UserActionFSM(StatesGroup):
    setpw_wait = State()
    setpw_confirm = State()
    setdesc_wait = State()
    addgrp_wait = State()
    rmgrp_wait = State()
    rmgrp_confirm = State()


# ═══════════════════════════════════════════════════════════════════
#  /userinfo
# ═══════════════════════════════════════════════════════════════════


def _back_callback_from_state(data: dict) -> str | None:
    if data.get("find_query"):
        tab = data.get("find_tab") or "users"
        page = data.get("find_page") or 0
        return f"find:{tab}:{page}"
    return None


def _group_hash(name: str) -> str:
    """8-char hash for compact group callback ids."""
    return hashlib.md5(name.encode()).hexdigest()[:8]


def _resolve_group_name(state_data: dict, hash8: str) -> str | None:
    cache: dict[str, str] = state_data.get("groups_cache", {})
    return cache.get(hash8)


def _cache_group_names(state_data: dict, group_names: list[str]) -> dict[str, str]:
    cache: dict[str, str] = state_data.get("groups_cache", {}).copy()
    for name in group_names:
        cache[_group_hash(name)] = name
    return cache


def _build_group_select_kb(group_names: list[str], prefix: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for name in group_names:
        h = _group_hash(name)
        row.append(InlineKeyboardButton(text=name, callback_data=f"{prefix}:{h}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    rows.append([
        InlineKeyboardButton(text="Ввести другое", callback_data=f"grpinput:{prefix}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="cancel"),
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def _format_history_rows(rows: list[dict], username: str) -> str:
    if not rows:
        return (
            f"<b>История действий: {_esc(username)}</b>\n\n"
            "Записей пока нет."
        )
    lines = [f"<b>История действий: {_esc(username)}</b>", ""]
    for i, r in enumerate(rows, 1):
        ts = _esc(r.get("timestamp", ""))
        cmd = _esc(r.get("command", ""))
        params = _esc(r.get("params", ""))
        success = r.get("success", 0)
        status = "OK" if success else "Ошибка"
        err = _esc(r.get("error", ""))
        line = f"  {i}. {ts} | {cmd} | {status}"
        if params:
            line += f" | {params}"
        if err:
            line += f" | {err}"
        lines.append(line)
    return "\n".join(lines)


def _build_user_context_menu(
    username: str,
    is_enabled: bool,
    is_locked: bool,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    """Build context menu with quick actions for a user."""
    rows: list[list[InlineKeyboardButton]] = []

    # First row: passwords
    rows.append([
        InlineKeyboardButton(text="Сброс пароля", callback_data=f"resetpw:{username}"),
        InlineKeyboardButton(text="Задать пароль", callback_data=f"setpw:{username}"),
    ])

    # Second row: status
    if is_enabled:
        rows.append([InlineKeyboardButton(text="Отключить", callback_data=f"disreq:{username}")])
    else:
        rows.append([InlineKeyboardButton(text="Включить", callback_data=f"enable:{username}")])

    # Third row: unlock, groups, sessions
    row2 = []
    if is_locked:
        row2.append(InlineKeyboardButton(text="Разблокировать", callback_data=f"unlock:{username}"))
    row2.append(InlineKeyboardButton(text="Группы", callback_data=f"usergroups:{username}"))
    row2.append(InlineKeyboardButton(text="Сессии", callback_data=f"usess:{username}"))
    rows.append(row2)

    # Fourth row: group membership actions
    rows.append([
        InlineKeyboardButton(text="Добавить в группу", callback_data=f"addgrp:{username}"),
        InlineKeyboardButton(text="Удалить из группы", callback_data=f"rmgrp:{username}"),
    ])

    # Fifth row: description
    rows.append([
        InlineKeyboardButton(text="Изменить описание", callback_data=f"setdesc:{username}"),
    ])

    # Sixth row: favorites, history, refresh
    rows.append([
        InlineKeyboardButton(text="В избранное", callback_data=f"addfav:{username}"),
        InlineKeyboardButton(text="История", callback_data=f"uhist:{username}"),
        InlineKeyboardButton(text="Обновить", callback_data=f"refresh:{username}"),
    ])

    # Back row
    back_row = []
    if back_callback:
        back_row.append(InlineKeyboardButton(text="← К поиску", callback_data=back_callback))
    back_row.append(InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin"))
    rows.append(back_row)

    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("userinfo", "ui", "user"))
async def cmd_userinfo(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Show detailed AD user information with context menu."""
    domain = await require_domain(message, state)
    if not domain:
        return

    username = (command.args or "").strip()
    if not username:
        await message.answer(
            "Использование: <code>/userinfo &lt;логин&gt;</code>\n"
            "Пример: <code>/userinfo ivanov.i</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(username):
        await message.answer(
            "Неверный формат логина (допустимы: буквы, цифры, . - _, макс. 20 символов)",
            parse_mode="HTML",
        )
        return

    wait_msg = await message.answer("Загрузка информации...")

    if domain == "all":
        lines = [f"<b>Пользователь: {_esc(username)} (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            user, error = await ad.get_user(username, server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or user is None:
                lines.append("  (не найден)")
                lines.append("")
                continue
            lines.append(format_user_info(user))
            lines.append("")

        lines.append("Для действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines)[:4000], parse_mode="HTML")
        return

    user, error = await ad.get_user(username, server=domain)
    if error:
        await safe_edit_text(wait_msg, 
            format_operation_error("userinfo", error),
            parse_mode="HTML",
        )
        return

    assert user is not None

    # Build context menu based on user state
    keyboard = _build_user_context_menu(
        username=user.sam_account_name or username,
        is_enabled=user.enabled,
        is_locked=user.locked_out,
    )

    await safe_edit_text(wait_msg, 
        format_user_info(user),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("uinfo:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_userinfo(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Show user info card from inline callbacks (e.g., /find results)."""
    username = parsed.first
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    user, error = await ad.get_user(username, server=domain)
    if error:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("userinfo", error),
            parse_mode="HTML",
        )
        return

    assert user is not None

    back_cb = _back_callback_from_state(data)

    keyboard = _build_user_context_menu(
        username=user.sam_account_name or username,
        is_enabled=user.enabled,
        is_locked=user.locked_out,
        back_callback=back_cb,
    )

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        format_user_info(user),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("usess:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_user_sessions(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Show active sessions for a user from context menu."""
    username = parsed.first
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    if domain == "all":
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            "Для просмотра сессий нужен конкретный домен. Выберите домен: /domain",
            parse_mode="HTML",
        )
        return

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Поиск сессий для {username}... (может занять время)")

    data, error = await ad.get_user_sessions(username, server=domain)
    if error or data is None:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("sessions", error or "Ошибка"),
            parse_mode="HTML",
        )
        return

    sessions = data.get("Sessions", [])
    user_name = data.get("UserName", username)

    data2 = await state.get_data()
    back_cb = _back_callback_from_state(data2)

    user_info, _ = await ad.get_user(username, server=domain)
    is_enabled = user_info.enabled if user_info else True
    is_locked = user_info.locked_out if user_info else False

    if not sessions:
        text = (
            f"<b>Сессии {_esc(user_name)} ({_esc(username)}):</b>\n\n"
            "Активных сессий не найдено."
        )
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            text,
            parse_mode="HTML",
            reply_markup=_build_user_context_menu(username, is_enabled, is_locked, back_callback=back_cb),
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

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=_build_user_context_menu(username, is_enabled, is_locked, back_callback=back_cb),
    )


@router.callback_query(F.data.startswith("refresh:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_refresh_user(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Refresh user info from context menu."""
    username = parsed.first
    await callback.answer("Обновление...")

    data = await state.get_data()
    domain = data.get("domain")

    user, error = await ad.get_user(username, server=domain)
    if error:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("userinfo", error),
            parse_mode="HTML",
        )
        return

    assert user is not None

    back_cb = _back_callback_from_state(data)

    keyboard = _build_user_context_menu(
        username=user.sam_account_name or username,
        is_enabled=user.enabled,
        is_locked=user.locked_out,
        back_callback=back_cb,
    )

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        format_user_info(user),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("uhist:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_user_history(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Show recent action history for this AD login."""
    username = parsed.first
    await callback.answer("Загрузка истории...")

    rows = await get_user_history(username, limit=20)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Назад к пользователю", callback_data=f"refresh:{username}")],
    ])

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        _format_history_rows(rows, username),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("usergroups:"))
async def callback_user_groups(callback: CallbackQuery, state: FSMContext) -> None:
    """Show user's group memberships from context menu."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    username = parts[1].strip()
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    user, error = await ad.get_user(username, server=domain)
    if error:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("группы пользователя", error),
            parse_mode="HTML",
        )
        return

    assert user is not None

    groups = user.member_of or []
    if not groups:
        text = f"Пользователь <code>{_esc(username)}</code> не состоит ни в одной группе."
    else:
        lines = [f"<b>Группы пользователя {_esc(username)} ({len(groups)}):</b>", ""]
        for i, group in enumerate(groups[:20], 1):
            # Extract CN from DN
            cn = group.split(",")[0].replace("CN=", "") if group.startswith("CN=") else group
            lines.append(f"  {i}. {_esc(cn)}")
        if len(groups) > 20:
            lines.append(f"\n  ...и ещё {len(groups) - 20}")
        text = "\n".join(lines)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Назад к пользователю", callback_data=f"refresh:{username}")],
    ])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("enable:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_enable(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Enable user account from context menu."""
    username = parsed.first
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    result = await ad.enable_user(username, server=domain)
    if result.success:
        await callback.answer("Учётная запись включена", show_alert=True)
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Включение учётной записи",
            f"Пользователь: {username}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "enable_user",
            "",
            True,
            None,
            target_login=username,
        )
        # Refresh user info
        user, _ = await ad.get_user(username, server=domain)
        if user:
            keyboard = _build_user_context_menu(username, user.enabled, user.locked_out)
            await safe_edit_text(callback.message,   # type: ignore[union-attr]
                format_user_info(user),
                parse_mode="HTML",
                reply_markup=keyboard,
            )
    else:
        await callback.answer(f"Ошибка: {result.error}", show_alert=True)
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "enable_user",
            "",
            False,
            result.error,
            target_login=username,
        )


@router.callback_query(F.data.startswith("unlock:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_unlock(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Unlock user account from context menu."""
    username = parsed.first
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    result = await ad.unlock_user(username, server=domain)
    if result.success:
        await callback.answer("Учётная запись разблокирована", show_alert=True)
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Разблокировка учётной записи",
            f"Пользователь: {username}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "unlock_user",
            "",
            True,
            None,
            target_login=username,
        )
        # Refresh user info
        user, _ = await ad.get_user(username, server=domain)
        if user:
            keyboard = _build_user_context_menu(username, user.enabled, user.locked_out)
            await safe_edit_text(callback.message,   # type: ignore[union-attr]
                format_user_info(user),
                parse_mode="HTML",
                reply_markup=keyboard,
            )
    else:
        await callback.answer(f"Ошибка: {result.error}", show_alert=True)
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "unlock_user",
            "",
            False,
            result.error,
            target_login=username,
        )


# ═══════════════════════════════════════════════════════════════════
#  /adduser  (FSM: first_name -> last_name -> username -> email ->
#             ou_path -> confirm)
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("adduser"))
async def cmd_adduser_start(message: Message, state: FSMContext) -> None:
    """Begin the user creation wizard."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return
    await state.clear()
    await state.update_data(domain=domain)
    await state.set_state(CreateUserFSM.first_name)
    await message.answer(
        "<b>Создание пользователя AD — Шаг 1/5</b>\n"
        "Введите <b>имя</b> пользователя (или /cancel для отмены):",
        parse_mode="HTML",
    )


@router.message(CreateUserFSM.first_name)
async def fsm_first_name(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text or len(text) > 64:
        await message.answer("Имя не может быть пустым и должно быть до 64 символов. Попробуйте снова:")
        return
    await state.update_data(first_name=text)
    await state.set_state(CreateUserFSM.last_name)
    await message.answer(
        "<b>Шаг 2/5</b>\nВведите <b>фамилию</b> пользователя:",
        parse_mode="HTML",
    )


@router.message(CreateUserFSM.last_name)
async def fsm_last_name(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text or len(text) > 64:
        await message.answer("Фамилия не может быть пустой и должна быть до 64 символов. Попробуйте снова:")
        return
    await state.update_data(last_name=text)
    await state.set_state(CreateUserFSM.username)
    await message.answer(
        "<b>Шаг 3/5</b>\nВведите желаемый <b>логин</b> (sAMAccountName):",
        parse_mode="HTML",
    )


@router.message(CreateUserFSM.username)
async def fsm_username(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not validate_username(text):
        await message.answer(
            "Логин может содержать только буквы, цифры, . - _, макс. 20 символов. Попробуйте снова:"
        )
        return
    await state.update_data(username=text)
    await state.set_state(CreateUserFSM.email)
    await message.answer(
        "<b>Шаг 4/5</b>\n"
        "Введите <b>email</b> (или отправьте <code>-</code> чтобы пропустить):",
        parse_mode="HTML",
    )


@router.message(CreateUserFSM.email)
async def fsm_email(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    email = "" if text == "-" else text
    if email and not validate_email(email):
        await message.answer("Неверный формат email. Попробуйте снова или отправьте <code>-</code> чтобы пропустить:",
                             parse_mode="HTML")
        return
    await state.update_data(email=email)
    await state.set_state(CreateUserFSM.ou_path)

    default_ou = settings.ad.base_ou
    await message.answer(
        "<b>Шаг 5/5</b>\n"
        f"Введите <b>путь OU</b> (Distinguished Name) для нового пользователя,\n"
        f"или отправьте <code>-</code> для значения по умолчанию:\n"
        f"<code>{default_ou}</code>",
        parse_mode="HTML",
    )


@router.message(CreateUserFSM.ou_path)
async def fsm_ou_path(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    ou_path = settings.ad.base_ou if text == "-" else text
    if not ou_path or not validate_ou_path(ou_path):
        await message.answer("Неверный путь OU. Должен начинаться с OU= или CN= и содержать DC=. Попробуйте снова:")
        return
    await state.update_data(ou_path=ou_path)
    await state.set_state(CreateUserFSM.confirm)

    data = await state.get_data()
    from bot.utils.helpers import _esc
    summary = (
        "<b>Подтверждение создания пользователя:</b>\n\n"
        f"Имя:    <code>{_esc(data['first_name'])}</code>\n"
        f"Фамилия: <code>{_esc(data['last_name'])}</code>\n"
        f"Логин:   <code>{_esc(data['username'])}</code>\n"
        f"Email:   <code>{_esc(data.get('email') or 'N/A')}</code>\n"
        f"OU:      <code>{_esc(ou_path)}</code>\n"
        f"\nПароль будет сгенерирован автоматически."
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Создать", callback_data="adduser:confirm"),
                InlineKeyboardButton(text="Отмена", callback_data="adduser:cancel"),
            ],
        ]
    )
    await message.answer(summary, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data == "adduser:confirm", CreateUserFSM.confirm)
async def fsm_confirm_create(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute user creation after confirmation."""
    await callback.answer()
    data = await state.get_data()
    domain = data.get("domain")
    await state.clear()
    if domain:
        await state.update_data(domain=domain)

    await callback.message.edit_reply_markup(reply_markup=None)  # type: ignore[union-attr]

    wait_msg = await callback.message.answer("Создание пользователя...")  # type: ignore[union-attr]

    result, generated_password = await ad.create_user(
        username=data["username"],
        first_name=data["first_name"],
        last_name=data["last_name"],
        ou_path=data["ou_path"],
        email=data.get("email", ""),
        server=data.get("domain"),
    )

    if result.success:
        text = format_operation_success(
            f"Пользователь <code>{data['username']}</code> создан",
            f"Пароль: <tg-spoiler>{generated_password}</tg-spoiler>\n"
            f"(необходимо сменить при первом входе)",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Создание пользователя",
            f"Логин: {data['username']} | OU: {data['ou_path']}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "create_user",
            f"ou={data['ou_path']}",
            True,
            None,
            target_login=data["username"],
        )
    else:
        text = format_operation_error(
            "создание пользователя", result.error or "Неизвестная ошибка",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "create_user",
            f"ou={data['ou_path']}",
            False,
            result.error,
            target_login=data["username"],
        )

    await safe_edit_text(wait_msg, text, parse_mode="HTML")


@router.callback_query(F.data == "adduser:cancel", CreateUserFSM.confirm)
async def fsm_cancel_create(callback: CallbackQuery, state: FSMContext) -> None:
    """Cancel user creation."""
    await callback.answer("Создание отменено.")
    data = await state.get_data()
    domain = data.get("domain")
    await state.clear()
    if domain:
        await state.update_data(domain=domain)
    await safe_edit_text(callback.message, "Создание пользователя отменено.")  # type: ignore[union-attr]


# ═══════════════════════════════════════════════════════════════════
#  /cancel  (global FSM cancel)
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    """Cancel any active FSM dialog."""
    current = await state.get_state()
    if current is None:
        await message.answer("Нечего отменять.")
        return
    data = await state.get_data()
    domain = data.get("domain")
    await state.clear()
    if domain:
        await state.update_data(domain=domain)
    await message.answer("Операция отменена.")


# ═══════════════════════════════════════════════════════════════════
#  /resetpw  (with inline confirmation)
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("resetpw", "rp", "reset"))
async def cmd_resetpw(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Ask for confirmation before resetting a user's password."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    username = (command.args or "").strip()
    if not username:
        await message.answer(
            "Использование: <code>/resetpw &lt;логин&gt;</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(username):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Подтвердить сброс",
                    callback_data=f"resetpw:{username}",
                ),
                InlineKeyboardButton(text="Отмена", callback_data="cancel"),
            ],
        ]
    )
    await message.answer(
        f"Сбросить пароль для <code>{username}</code>?\n"
        "Новый пароль будет сгенерирован автоматически.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("resetpw:"))
async def callback_resetpw(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute password reset after confirmation."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Invalid request.", show_alert=True)
        return

    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин.", show_alert=True)
        return

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    result, new_password = await ad.reset_password(username, server=domain)
    if result.success:
        text = format_operation_success(
            f"Пароль сброшен для <code>{username}</code>",
            f"Новый пароль: <tg-spoiler>{new_password}</tg-spoiler>\n"
            f"Сменить при следующем входе: "
            f"{'Да' if settings.ad.force_change_password else 'Нет'}",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Сброс пароля",
            f"Пользователь: {username}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "reset_password",
            "",
            True,
            None,
            target_login=username,
        )
    else:
        text = format_operation_error(
            "сброс пароля", result.error or "Неизвестная ошибка",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "reset_password",
            "",
            False,
            result.error,
            target_login=username,
        )

    await safe_edit_text(callback.message, text, parse_mode="HTML")  # type: ignore[union-attr]


# ═══════════════════════════════════════════════════════════════════
#  Manual set password (from context menu)
# ═══════════════════════════════════════════════════════════════════


@router.callback_query(F.data.startswith("setpw:"))
async def callback_setpw_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Invalid request.", show_alert=True)
        return

    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин.", show_alert=True)
        return

    data = await state.get_data()
    domain = data.get("domain")
    if domain == "all":
        await callback.answer("Сначала выберите домен: /domain", show_alert=True)
        return

    await state.update_data(action_username=username)
    await state.set_state(UserActionFSM.setpw_wait)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"<b>Задать пароль для</b> <code>{_esc(username)}</code>\n\n"
        "Введите новый пароль:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
        ]),
    )


@router.message(UserActionFSM.setpw_wait)
async def setpw_wait(message: Message, state: FSMContext) -> None:
    password = (message.text or "").strip()
    if len(password) < 8:
        await message.answer("Пароль слишком короткий (мин. 8 символов). Введите снова:")
        return
    await state.update_data(action_password=password)
    await state.set_state(UserActionFSM.setpw_confirm)
    await message.answer("Повторите пароль для подтверждения:")


@router.message(UserActionFSM.setpw_confirm)
async def setpw_confirm(message: Message, state: FSMContext) -> None:
    confirm = (message.text or "").strip()
    data = await state.get_data()
    password = data.get("action_password", "")
    username = data.get("action_username", "")
    domain = data.get("domain")

    if confirm != password:
        await message.answer("Пароли не совпали. Введите новый пароль снова:")
        await state.set_state(UserActionFSM.setpw_wait)
        return

    result, _ = await ad.reset_password(username, new_password=password, server=domain)
    await state.set_state(None)
    if result.success:
        await message.answer(
            format_operation_success(
                f"Пароль установлен для <code>{_esc(username)}</code>",
                "Пароль сохранён. Сообщите пользователю безопасным каналом.",
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            message.bot, message.from_user,
            "Установка пароля",
            f"Пользователь: {username}",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "set_password",
            "",
            True,
            None,
            target_login=username,
        )
    else:
        await message.answer(
            format_operation_error("установка пароля", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "set_password",
            "",
            False,
            result.error,
            target_login=username,
        )


# ═══════════════════════════════════════════════════════════════════
#  Set description (from context menu)
# ═══════════════════════════════════════════════════════════════════


@router.callback_query(F.data.startswith("setdesc:"))
async def callback_setdesc_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Invalid request.", show_alert=True)
        return

    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин.", show_alert=True)
        return

    data = await state.get_data()
    domain = data.get("domain")
    if domain == "all":
        await callback.answer("Сначала выберите домен: /domain", show_alert=True)
        return

    await state.update_data(action_username=username)
    await state.set_state(UserActionFSM.setdesc_wait)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"<b>Изменить описание</b> для <code>{_esc(username)}</code>\n\n"
        "Введите новый текст описания:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
        ]),
    )


@router.message(UserActionFSM.setdesc_wait)
async def setdesc_wait(message: Message, state: FSMContext) -> None:
    description = (message.text or "").strip()
    if not description or len(description) > 1024:
        await message.answer("Описание должно быть от 1 до 1024 символов.")
        return

    data = await state.get_data()
    username = data.get("action_username", "")
    domain = data.get("domain")

    result = await ad.set_user_description(username, description, server=domain)
    await state.set_state(None)

    if result.success:
        await message.answer(
            format_operation_success(
                f"Описание пользователя <code>{_esc(username)}</code> обновлено",
                f"Описание: {_esc(description)}",
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            message.bot, message.from_user,
            "Изменение описания пользователя",
            f"Пользователь: {username} | Описание: {description[:100]}",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "set_description",
            f"desc={description[:100]}",
            True,
            None,
            target_login=username,
        )
    else:
        await message.answer(
            format_operation_error("изменение описания", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "set_description",
            f"desc={description[:100]}",
            False,
            result.error,
            target_login=username,
        )


# ═══════════════════════════════════════════════════════════════════
#  Add/remove group (from context menu)
# ═══════════════════════════════════════════════════════════════════


@router.callback_query(F.data.startswith("addgrp:"))
async def callback_addgrp_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Invalid request.", show_alert=True)
        return

    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин.", show_alert=True)
        return

    data = await state.get_data()
    domain = data.get("domain")
    if domain == "all":
        await callback.answer("Сначала выберите домен: /domain", show_alert=True)
        return

    await state.update_data(action_username=username)
    await state.set_state(UserActionFSM.addgrp_wait)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"<b>Добавить в группу</b> для <code>{_esc(username)}</code>\n\n"
        "Введите название группы или часть + <code>*</code> для поиска (например: <code>IT*</code>):",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
        ]),
    )


@router.message(UserActionFSM.addgrp_wait)
async def addgrp_wait(message: Message, state: FSMContext) -> None:
    group_name_raw = (message.text or "").strip()
    if not group_name_raw:
        await message.answer("Введите название группы.")
        return

    data = await state.get_data()
    username = data.get("action_username", "")
    domain = data.get("domain")

    query = group_name_raw.replace("*", "").strip()
    has_wildcard = "*" in group_name_raw

    if query and (has_wildcard or len(query) >= 2):
        result, error = await ad.search_groups(query=query, server=domain)
        if error or result is None:
            await message.answer("Ошибка поиска групп. Попробуйте позже.")
            return
        if result.count == 0:
            await message.answer(f"Группы по запросу '{_esc(query)}' не найдены.")
            return

        exact = next((g.name for g in result.groups if g.name.lower() == query.lower()), None)
        if has_wildcard or exact is None:
            names = [g.name for g in result.groups[:8]]
            cache = _cache_group_names(data, names)
            await state.update_data(groups_cache=cache)
            await message.answer(
                f"Найдено {result.count}. Выберите группу:",
                reply_markup=_build_group_select_kb(names, "addgrpsel"),
            )
            return
        group_name = exact
    else:
        group_name = group_name_raw

    if not validate_group_name(group_name):
        await message.answer("Неверное имя группы.")
        return

    result = await ad.add_to_group(username, group_name, server=domain)
    await state.set_state(None)

    if result.success:
        await message.answer(
            format_operation_success(
                f"Пользователь <code>{_esc(username)}</code> добавлен в группу",
                f"Группа: {_esc(group_name)}",
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            message.bot, message.from_user,
            "Добавление в группу",
            f"Пользователь: {username} | Группа: {group_name}",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "add_to_group",
            f"group={group_name}",
            True,
            None,
            target_login=username,
        )
    else:
        await message.answer(
            format_operation_error("добавление в группу", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "add_to_group",
            f"group={group_name}",
            False,
            result.error,
            target_login=username,
        )


@router.callback_query(F.data.startswith("rmgrp:"))
async def callback_rmgrp_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Invalid request.", show_alert=True)
        return

    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин.", show_alert=True)
        return

    data = await state.get_data()
    domain = data.get("domain")
    if domain == "all":
        await callback.answer("Сначала выберите домен: /domain", show_alert=True)
        return

    await state.update_data(action_username=username)
    await state.set_state(UserActionFSM.rmgrp_wait)

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"<b>Удалить из группы</b> для <code>{_esc(username)}</code>\n\n"
        "Введите название группы или часть + <code>*</code> для поиска (например: <code>IT*</code>):",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
        ]),
    )


@router.message(UserActionFSM.rmgrp_wait)
async def rmgrp_wait(message: Message, state: FSMContext) -> None:
    group_name_raw = (message.text or "").strip()
    if not group_name_raw:
        await message.answer("Введите название группы.")
        return

    data = await state.get_data()
    username = data.get("action_username", "")
    domain = data.get("domain")

    query = group_name_raw.replace("*", "").strip()
    has_wildcard = "*" in group_name_raw

    if query and (has_wildcard or len(query) >= 2):
        result, error = await ad.search_groups(query=query, server=domain)
        if error or result is None:
            await message.answer("Ошибка поиска групп. Попробуйте позже.")
            return
        if result.count == 0:
            await message.answer(f"Группы по запросу '{_esc(query)}' не найдены.")
            return

        exact = next((g.name for g in result.groups if g.name.lower() == query.lower()), None)
        if has_wildcard or exact is None:
            names = [g.name for g in result.groups[:8]]
            cache = _cache_group_names(data, names)
            await state.update_data(groups_cache=cache)
            await message.answer(
                f"Найдено {result.count}. Выберите группу:",
                reply_markup=_build_group_select_kb(names, "rmgrpsel"),
            )
            return
        group_name = exact
    else:
        group_name = group_name_raw

    if not validate_group_name(group_name):
        await message.answer("Неверное имя группы.")
        return

    await state.update_data(action_group=group_name)
    await state.set_state(UserActionFSM.rmgrp_confirm)

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Подтвердить удаление", callback_data="rmgrpdo"),
                InlineKeyboardButton(text="Отмена", callback_data="cancel"),
            ]
        ]
    )
    await message.answer(
        f"Удалить <code>{_esc(username)}</code> из группы <b>{_esc(group_name)}</b>?",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("addgrpsel:"))
async def callback_add_group_select(callback: CallbackQuery, state: FSMContext) -> None:
    """Handle group selection for add-to-group flow."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    data = await state.get_data()
    username = data.get("action_username", "")
    domain = data.get("domain")
    group_name = _resolve_group_name(data, parts[1])
    if not group_name:
        await callback.answer("Группа не найдена.", show_alert=True)
        return

    await callback.answer("Добавление...")

    result = await ad.add_to_group(username, group_name, server=domain)
    await state.set_state(None)

    if result.success:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_success(
                f"Пользователь <code>{_esc(username)}</code> добавлен в группу",
                f"Группа: {_esc(group_name)}",
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Добавление в группу",
            f"Пользователь: {username} | Группа: {group_name}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "add_to_group",
            f"group={group_name}",
            True,
            None,
            target_login=username,
        )
    else:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("добавление в группу", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "add_to_group",
            f"group={group_name}",
            False,
            result.error,
            target_login=username,
        )


@router.callback_query(F.data.startswith("rmgrpsel:"))
async def callback_rm_group_select(callback: CallbackQuery, state: FSMContext) -> None:
    """Handle group selection for remove-from-group flow."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    data = await state.get_data()
    username = data.get("action_username", "")
    group_name = _resolve_group_name(data, parts[1])
    if not group_name:
        await callback.answer("Группа не найдена.", show_alert=True)
        return

    await callback.answer()

    await state.update_data(action_group=group_name)
    await state.set_state(UserActionFSM.rmgrp_confirm)

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Подтвердить удаление", callback_data="rmgrpdo"),
                InlineKeyboardButton(text="Отмена", callback_data="cancel"),
            ]
        ]
    )

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Удалить <code>{_esc(username)}</code> из группы <b>{_esc(group_name)}</b>?",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data == "rmgrpdo", UserActionFSM.rmgrp_confirm)
async def callback_rm_group_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Confirm removal from group."""
    await callback.answer("Удаление...")

    data = await state.get_data()
    username = data.get("action_username", "")
    group_name = data.get("action_group", "")
    domain = data.get("domain")

    result = await ad.remove_from_group(username, group_name, server=domain)
    await state.set_state(None)

    if result.success:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_success(
                f"Пользователь <code>{_esc(username)}</code> удалён из группы",
                f"Группа: {_esc(group_name)}",
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Удаление из группы",
            f"Пользователь: {username} | Группа: {group_name}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "remove_from_group",
            f"group={group_name}",
            True,
            None,
            target_login=username,
        )
    else:
        await safe_edit_text(callback.message,  # type: ignore[union-attr]
            format_operation_error("удаление из группы", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "remove_from_group",
            f"group={group_name}",
            False,
            result.error,
            target_login=username,
        )


@router.callback_query(F.data.startswith("grpinput:"))
async def callback_group_input_again(callback: CallbackQuery, state: FSMContext) -> None:
    """Return to group input prompt after suggestions."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    mode = parts[1]
    await callback.answer()

    data = await state.get_data()
    username = data.get("action_username", "")

    if mode == "addgrpsel":
        await state.set_state(UserActionFSM.addgrp_wait)
        text = (
            f"<b>Добавить в группу</b> для <code>{_esc(username)}</code>\n\n"
            "Введите название группы или часть + <code>*</code> для поиска (например: <code>IT*</code>):"
        )
    else:
        await state.set_state(UserActionFSM.rmgrp_wait)
        text = (
            f"<b>Удалить из группы</b> для <code>{_esc(username)}</code>\n\n"
            "Введите название группы или часть + <code>*</code> для поиска (например: <code>IT*</code>):"
        )

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
        ]),
    )


# ═══════════════════════════════════════════════════════════════════
#  /disableuser  (with inline confirmation)
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("disableuser", "dis", "disable"))
async def cmd_disableuser(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Ask for confirmation before disabling a user account."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    username = (command.args or "").strip()
    if not username:
        await message.answer(
            "Использование: <code>/disableuser &lt;логин&gt;</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(username):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Подтвердить отключение",
                    callback_data=f"disable:{username}",
                ),
                InlineKeyboardButton(text="Отмена", callback_data="cancel"),
            ],
        ]
    )
    await message.answer(
        f"Отключить учётную запись <code>{username}</code>?\n"
        "Пользователь не сможет войти в систему.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("disreq:"))
@with_parsed_callback(min_parts=1, validator=validate_username)
async def callback_disable_request(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback) -> None:
    """Ask for confirmation before disabling from context menu."""
    username = parsed.first
    await callback.answer()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Подтвердить отключение", callback_data=f"disable:{username}"),
                InlineKeyboardButton(text="Отмена", callback_data="cancel"),
            ]
        ]
    )

    await safe_edit_text(callback.message,  # type: ignore[union-attr]
        f"Отключить учётную запись <code>{_esc(username)}</code>?\n"
        "Пользователь не сможет войти в систему.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("disable:"))
async def callback_disable(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute account disable after confirmation."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Invalid request.", show_alert=True)
        return

    username = parts[1].strip()
    if not validate_username(username):
        await callback.answer("Неверный логин.", show_alert=True)
        return

    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    result = await ad.disable_user(username, server=domain)
    if result.success:
        text = format_operation_success(
            f"Учётная запись <code>{username}</code> отключена",
        )
        await notify_admin_action(
            callback.bot, callback.from_user,
            "Отключение учётной записи",
            f"Пользователь: {username}",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "disable_user",
            "",
            True,
            None,
            target_login=username,
        )
    else:
        text = format_operation_error(
            "отключение учётной записи", result.error or "Неизвестная ошибка",
        )
        await log_user_action(
            callback.from_user.id,
            callback.from_user.full_name,
            "disable_user",
            "",
            False,
            result.error,
            target_login=username,
        )

    await safe_edit_text(callback.message, text, parse_mode="HTML")  # type: ignore[union-attr]


# ═══════════════════════════════════════════════════════════════════
#  /enableuser
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("enableuser", "en", "enable"))
async def cmd_enableuser(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Enable a previously disabled AD account."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    username = (command.args or "").strip()
    if not username:
        await message.answer(
            "Использование: <code>/enableuser &lt;логин&gt;</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(username):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    result = await ad.enable_user(username, server=domain)
    if result.success:
        await message.answer(
            format_operation_success(f"Учётная запись <code>{username}</code> включена"),
            parse_mode="HTML",
        )
        await notify_admin_action(
            message.bot, message.from_user,
            "Включение учётной записи",
            f"Пользователь: {username}",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "enable_user",
            "",
            True,
            None,
            target_login=username,
        )
    else:
        await message.answer(
            format_operation_error("включение учётной записи", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "enable_user",
            "",
            False,
            result.error,
            target_login=username,
        )


# ═══════════════════════════════════════════════════════════════════
#  /unlockuser
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("unlockuser"))
async def cmd_unlockuser(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Unlock a locked-out AD account."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    username = (command.args or "").strip()
    if not username:
        await message.answer(
            "Использование: <code>/unlockuser &lt;логин&gt;</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(username):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    result = await ad.unlock_user(username, server=domain)
    if result.success:
        data = result.data or {}
        extra = ""
        if not data.get("WasLocked", True):
            extra = "\n(учётная запись не была заблокирована)"
        await message.answer(
            format_operation_success(
                f"Учётная запись <code>{username}</code> разблокирована",
                extra,
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            message.bot, message.from_user,
            "Разблокировка учётной записи",
            f"Пользователь: {username}",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "unlock_user",
            "",
            True,
            None,
            target_login=username,
        )
    else:
        await message.answer(
            format_operation_error("разблокировка", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "unlock_user",
            "",
            False,
            result.error,
            target_login=username,
        )


# ═══════════════════════════════════════════════════════════════════
#  /setdescription
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("setdescription"))
async def cmd_set_description(message: Message, command: CommandObject, state: FSMContext) -> None:
    """Set description on an AD user: /setdescription <login> <text>."""
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    raw_args = (command.args or "").strip()
    if not raw_args or " " not in raw_args:
        await message.answer(
            "Использование: <code>/setdescription &lt;логин&gt; &lt;описание&gt;</code>\n"
            "Пример: <code>/setdescription ivanov.i Инженер техподдержки</code>",
            parse_mode="HTML",
        )
        return

    username, description = raw_args.split(" ", 1)
    description = description.strip()

    if not validate_username(username):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    if not description or len(description) > 1024:
        await message.answer("Описание должно быть от 1 до 1024 символов.", parse_mode="HTML")
        return

    result = await ad.set_user_description(username, description, server=domain)
    if result.success:
        await message.answer(
            format_operation_success(
                f"Описание пользователя <code>{_esc(username)}</code> обновлено",
                f"Описание: {_esc(description)}",
            ),
            parse_mode="HTML",
        )
        await notify_admin_action(
            message.bot, message.from_user,
            "Изменение описания пользователя",
            f"Пользователь: {username} | Описание: {description[:100]}",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "set_description",
            f"desc={description[:100]}",
            True,
            None,
            target_login=username,
        )
    else:
        await message.answer(
            format_operation_error("изменение описания", result.error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        await log_user_action(
            message.from_user.id,
            message.from_user.full_name,
            "set_description",
            f"desc={description[:100]}",
            False,
            result.error,
            target_login=username,
        )


# ═══════════════════════════════════════════════════════════════════
#  Favorites: /favorites, /fav, /addfav, /removefav
# ═══════════════════════════════════════════════════════════════════


@router.message(Command("favorites", "fav"))
async def cmd_favorites(message: Message) -> None:
    """Show user's favorite AD users."""
    user_id = message.from_user.id if message.from_user else 0

    favs = await get_favorites(user_id, limit=20)

    if not favs:
        await message.answer(
            "У вас нет избранных пользователей.\n\n"
            "Добавить пользователя в избранное:\n"
            "• Нажмите <b>В избранное</b> в меню пользователя после /userinfo\n"
            "• Или используйте команду: <code>/addfav логин</code>",
            parse_mode="HTML",
        )
        return

    # Build keyboard with favorite users
    rows: list[list[InlineKeyboardButton]] = []
    for fav in favs:
        login = fav["ad_login"]
        label = fav.get("label") or login
        rows.append([
            InlineKeyboardButton(text=label, callback_data=f"favinfo:{login}"),
            InlineKeyboardButton(text="✕", callback_data=f"removefav:{login}"),
        ])

    rows.append([InlineKeyboardButton(text="Обновить", callback_data="favrefresh")])

    await message.answer(
        f"<b>Избранные пользователи ({len(favs)}):</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(Command("addfav"))
async def cmd_addfav(message: Message, command: CommandObject) -> None:
    """Add a user to favorites: /addfav <login> [label]."""
    user_id = message.from_user.id if message.from_user else 0
    args = (command.args or "").strip()

    if not args:
        await message.answer(
            "Использование: <code>/addfav &lt;логин&gt; [метка]</code>\n"
            "Пример: <code>/addfav ivanov.i Иванов</code>",
            parse_mode="HTML",
        )
        return

    parts = args.split(maxsplit=1)
    login = parts[0]
    label = parts[1] if len(parts) > 1 else None

    if not validate_username(login):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    success = await add_favorite(user_id, login, label)
    if success:
        await message.answer(
            f"Пользователь <code>{_esc(login)}</code> добавлен в избранное.",
            parse_mode="HTML",
        )
    else:
        await message.answer("Не удалось добавить в избранное.")


@router.message(Command("removefav"))
async def cmd_removefav(message: Message, command: CommandObject) -> None:
    """Remove a user from favorites: /removefav <login>."""
    user_id = message.from_user.id if message.from_user else 0
    login = (command.args or "").strip()

    if not login:
        await message.answer(
            "Использование: <code>/removefav &lt;логин&gt;</code>",
            parse_mode="HTML",
        )
        return

    if not validate_username(login):
        await message.answer("Неверный формат логина.", parse_mode="HTML")
        return

    success = await remove_favorite(user_id, login)
    if success:
        await message.answer(
            f"Пользователь <code>{_esc(login)}</code> удалён из избранного.",
            parse_mode="HTML",
        )
    else:
        await message.answer("Пользователь не найден в избранном.")


@router.callback_query(F.data.startswith("addfav:"))
async def callback_addfav(callback: CallbackQuery) -> None:
    """Add user to favorites from context menu."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    login = parts[1].strip()
    user_id = callback.from_user.id

    # Check if already in favorites
    if await is_favorite(user_id, login):
        await callback.answer("Уже в избранном", show_alert=True)
        return

    success = await add_favorite(user_id, login)
    if success:
        await callback.answer("Добавлено в избранное")
    else:
        await callback.answer("Не удалось добавить", show_alert=True)


@router.callback_query(F.data.startswith("removefav:"))
async def callback_removefav(callback: CallbackQuery) -> None:
    """Remove user from favorites."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    login = parts[1].strip()
    user_id = callback.from_user.id

    success = await remove_favorite(user_id, login)
    if success:
        await callback.answer("Удалено из избранного")
        # Refresh favorites list
        favs = await get_favorites(user_id, limit=20)
        if not favs:
            await safe_edit_text(callback.message,   # type: ignore[union-attr]
                "Избранное пусто.",
                parse_mode="HTML",
            )
            return

        rows: list[list[InlineKeyboardButton]] = []
        for fav in favs:
            fav_login = fav["ad_login"]
            label = fav.get("label") or fav_login
            rows.append([
                InlineKeyboardButton(text=label, callback_data=f"favinfo:{fav_login}"),
                InlineKeyboardButton(text="✕", callback_data=f"removefav:{fav_login}"),
            ])
        rows.append([InlineKeyboardButton(text="Обновить", callback_data="favrefresh")])

        await callback.message.edit_reply_markup(  # type: ignore[union-attr]
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    else:
        await callback.answer("Не найдено в избранном", show_alert=True)


@router.callback_query(F.data.startswith("favinfo:"))
async def callback_favinfo(callback: CallbackQuery, state: FSMContext) -> None:
    """Show user info from favorites."""
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        await callback.answer("Ошибка", show_alert=True)
        return

    login = parts[1].strip()
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")

    user, error = await ad.get_user(login, server=domain)
    if error:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("userinfo", error),
            parse_mode="HTML",
        )
        return

    assert user is not None

    keyboard = _build_user_context_menu(
        username=user.sam_account_name or login,
        is_enabled=user.enabled,
        is_locked=user.locked_out,
    )

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        format_user_info(user),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data == "favrefresh")
async def callback_favrefresh(callback: CallbackQuery) -> None:
    """Refresh favorites list."""
    user_id = callback.from_user.id
    await callback.answer("Обновление...")

    favs = await get_favorites(user_id, limit=20)
    if not favs:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Избранное пусто.",
            parse_mode="HTML",
        )
        return

    rows: list[list[InlineKeyboardButton]] = []
    for fav in favs:
        login = fav["ad_login"]
        label = fav.get("label") or login
        rows.append([
            InlineKeyboardButton(text=label, callback_data=f"favinfo:{login}"),
            InlineKeyboardButton(text="✕", callback_data=f"removefav:{login}"),
        ])
    rows.append([InlineKeyboardButton(text="Обновить", callback_data="favrefresh")])

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"<b>Избранные пользователи ({len(favs)}):</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
