"""
Group management handlers: /groups, /addtogroup, /removefromgroup, /groupmembers.

Provides interactive navigation: group list -> members -> add/remove users.
"""

from __future__ import annotations

import hashlib
from math import ceil

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config.settings import DOMAINS
from bot.models.schemas import GroupInfo, GroupListResult
from bot.services.ad_service import ADService
from bot.services.audit_log import log_user_action
from bot.services.audit_notifier import notify_admin_action
from bot.utils.helpers import (
    _esc,
    format_operation_error,
    format_operation_success,
    require_domain,
    resolve_domains,
    validate_username,
)
from bot.utils.telegram import safe_edit_text

router = Router(name="group_management")

ad = ADService()

GROUPS_PER_PAGE = 10
MEMBERS_PER_PAGE = 15


# ── FSM states ──────────────────────────────────────────────────


class GroupActionFSM(StatesGroup):
    selecting_user = State()
    confirm_action = State()
    editing_description = State()


# ── Helpers ─────────────────────────────────────────────────────


def _group_hash(name: str) -> str:
    """8-char hex hash of group name for compact callback_data."""
    return hashlib.md5(name.encode()).hexdigest()[:8]


def _resolve_group_name(state_data: dict, hash8: str) -> str | None:
    """Look up full group name from hash in FSM cache."""
    cache: dict[str, str] = state_data.get("groups_cache", {})
    return cache.get(hash8)


def _build_group_list_text(result: GroupListResult, page: int, query: str = "") -> str:
    """Format paginated group list."""
    total_pages = max(1, ceil(result.count / GROUPS_PER_PAGE))
    start = page * GROUPS_PER_PAGE
    end = start + GROUPS_PER_PAGE
    groups_page = result.groups[start:end]

    if query:
        header = f"Группы по запросу '{_esc(query)}' ({result.count}, стр. {page + 1}/{total_pages}):"
    else:
        header = f"Группы безопасности ({result.count}, стр. {page + 1}/{total_pages}):"

    lines = [f"<b>{header}</b>", ""]
    for i, g in enumerate(groups_page, start=start + 1):
        mc = f"{g.member_count} чел." if g.member_count >= 0 else "?"
        desc = f" - {_esc(g.description)}" if g.description else ""
        lines.append(f"  {i}. {_esc(g.name)} ({mc}){desc}")

    if not groups_page:
        lines.append("  (нет результатов)")

    return "\n".join(lines)


def _build_group_list_kb(
    result: GroupListResult, page: int, query: str = "",
) -> InlineKeyboardMarkup:
    """Inline keyboard for group list: group buttons + pagination."""
    total_pages = max(1, ceil(result.count / GROUPS_PER_PAGE))
    start = page * GROUPS_PER_PAGE
    end = start + GROUPS_PER_PAGE
    groups_page = result.groups[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    # Group buttons (2 per row)
    row: list[InlineKeyboardButton] = []
    for g in groups_page:
        h = _group_hash(g.name)
        row.append(InlineKeyboardButton(text=g.name, callback_data=f"grpm:{h}:0"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    # Pagination row
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if query:
            prefix = f"grpq:{query[:20]}"
        else:
            prefix = "grps"
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀ Назад", callback_data=f"{prefix}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="Вперёд ▶", callback_data=f"{prefix}:{page + 1}"))
        rows.append(nav)

    # Menu back button
    rows.append([InlineKeyboardButton(text="← Сисадминство", callback_data="menu:sysadmin")])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def _build_members_text(group_name: str, members: list, page: int) -> str:
    """Format paginated member list."""
    total = len(members)
    total_pages = max(1, ceil(total / MEMBERS_PER_PAGE))
    start = page * MEMBERS_PER_PAGE
    end = start + MEMBERS_PER_PAGE
    page_members = members[start:end]

    lines = [
        f"<b>Группа: {_esc(group_name)}</b> ({total}, стр. {page + 1}/{total_pages}):",
        "",
    ]

    if not page_members:
        lines.append("  (пусто)")
    else:
        for i, m in enumerate(page_members, start=start + 1):
            status = "+" if m.get("Enabled", True) else "-"
            sam = m.get("SamAccountName", "?")
            name = m.get("Name", "")
            lines.append(f"  {i}. [{status}] <code>{_esc(sam)}</code> - {_esc(name)}")

    return "\n".join(lines)


def _build_members_kb(group_name: str, members: list, page: int) -> InlineKeyboardMarkup:
    """Inline keyboard for member list: pagination + add/remove + back."""
    h = _group_hash(group_name)
    total = len(members)
    total_pages = max(1, ceil(total / MEMBERS_PER_PAGE))

    rows: list[list[InlineKeyboardButton]] = []

    # Pagination
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"grpm:{h}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"grpm:{h}:{page + 1}"))
        rows.append(nav)

    # Actions
    rows.append([
        InlineKeyboardButton(text="+ Добавить", callback_data=f"grpa:{h}"),
        InlineKeyboardButton(text="- Удалить", callback_data=f"grpr:{h}"),
    ])
    rows.append([
        InlineKeyboardButton(text="Описание", callback_data=f"grpd:{h}"),
    ])

    # Back
    rows.append([
        InlineKeyboardButton(text="← К списку групп", callback_data="grps:0"),
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _cache_groups(state: FSMContext, result: GroupListResult) -> None:
    """Store group name -> hash mapping in FSM data."""
    data = await state.get_data()
    cache: dict[str, str] = data.get("groups_cache", {})
    for g in result.groups:
        cache[_group_hash(g.name)] = g.name
    await state.update_data(groups_cache=cache)


# ── /groups command ─────────────────────────────────────────────


@router.message(Command("groups"))
async def cmd_groups(message: Message, command: CommandObject, state: FSMContext) -> None:
    """List security groups with optional search query."""
    domain = await require_domain(message, state)
    if not domain:
        return

    query = (command.args or "").strip()
    wait_msg = await message.answer("Загрузка групп...")

    if domain == "all":
        lines = ["<b>Группы безопасности (все домены)</b>", ""]
        for d in resolve_domains(domain):
            label = DOMAINS.get(d, {}).get("label", d)
            result, error = await ad.search_groups(query=query, server=d)
            lines.append(f"<b>{_esc(label)} ({d})</b>")
            if error or result is None:
                lines.append("  (ошибка получения списка)")
                lines.append("")
                continue
            if result.count == 0:
                text = "  (группы не найдены)"
                if query:
                    text = f"  (по запросу '{_esc(query)}' нет результатов)"
                lines.append(text)
            else:
                page_groups = result.groups[:GROUPS_PER_PAGE]
                for i, g in enumerate(page_groups, start=1):
                    desc = f" - {_esc(g.description)}" if g.description else ""
                    lines.append(f"  {i}. {_esc(g.name)}{desc}")
                if result.count > GROUPS_PER_PAGE:
                    lines.append(f"  ... и ещё {result.count - GROUPS_PER_PAGE}")
            lines.append("")

        lines.append("Для точечных действий выберите домен: /domain")
        await safe_edit_text(wait_msg, "\n".join(lines), parse_mode="HTML")
        return

    result, error = await ad.search_groups(query=query, server=domain)
    if error or result is None:
        await safe_edit_text(wait_msg, 
            format_operation_error("поиск групп", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    if result.count == 0:
        text = "Группы не найдены."
        if query:
            text = f"Группы по запросу '{_esc(query)}' не найдены."
        await safe_edit_text(wait_msg, text, parse_mode="HTML")
        return

    await _cache_groups(state, result)
    await state.update_data(groups_result=[g.model_dump() for g in result.groups], groups_query=query)

    await safe_edit_text(wait_msg, 
        _build_group_list_text(result, page=0, query=query),
        parse_mode="HTML",
        reply_markup=_build_group_list_kb(result, page=0, query=query),
    )


# ── Pagination: group list ──────────────────────────────────────


@router.callback_query(F.data.regexp(r"^grps:(\d+)$"))
async def callback_groups_page(callback: CallbackQuery, state: FSMContext) -> None:
    """Paginate all groups."""
    page = int((callback.data or "").split(":")[1])
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    groups_raw = data.get("groups_result")

    if not groups_raw:
        result, error = await ad.search_groups(server=domain)
        if error or result is None:
            await callback.answer("Ошибка загрузки групп.", show_alert=True)
            return
        await _cache_groups(state, result)
        await state.update_data(groups_result=[g.model_dump() for g in result.groups], groups_query="")
    else:
        result = GroupListResult(
            groups=[GroupInfo.model_validate(g) for g in groups_raw],
            count=len(groups_raw),
        )

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_group_list_text(result, page=page),
        parse_mode="HTML",
        reply_markup=_build_group_list_kb(result, page=page),
    )


@router.callback_query(F.data.regexp(r"^grpq:.+:\d+$"))
async def callback_groups_search_page(callback: CallbackQuery, state: FSMContext) -> None:
    """Paginate searched groups."""
    parts = (callback.data or "").split(":")
    query = parts[1]
    page = int(parts[2])
    await callback.answer()

    data = await state.get_data()
    groups_raw = data.get("groups_result")

    if not groups_raw:
        domain = data.get("domain")
        result, error = await ad.search_groups(query=query, server=domain)
        if error or result is None:
            await callback.answer("Ошибка загрузки групп.", show_alert=True)
            return
        await _cache_groups(state, result)
        await state.update_data(groups_result=[g.model_dump() for g in result.groups], groups_query=query)
    else:
        result = GroupListResult(
            groups=[GroupInfo.model_validate(g) for g in groups_raw],
            count=len(groups_raw),
        )

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_group_list_text(result, page=page, query=query),
        parse_mode="HTML",
        reply_markup=_build_group_list_kb(result, page=page, query=query),
    )


# ── Group members view ──────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^grpm:[a-f0-9]{8}:\d+$"))
async def callback_group_members(callback: CallbackQuery, state: FSMContext) -> None:
    """Show members of a group with pagination."""
    parts = (callback.data or "").split(":")
    hash8 = parts[1]
    page = int(parts[2])
    await callback.answer()

    data = await state.get_data()
    group_name = _resolve_group_name(data, hash8)
    if not group_name:
        await callback.answer("Группа не найдена в кэше.", show_alert=True)
        return

    domain = data.get("domain")
    group, error = await ad.get_group_members(group_name, server=domain)
    if error or group is None:
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            format_operation_error("участники группы", error or "Неизвестная ошибка"),
            parse_mode="HTML",
        )
        return

    # Convert members to dicts for pagination
    members_raw = []
    for m in group.members:
        members_raw.append({
            "SamAccountName": m.sam_account_name,
            "Name": m.name,
            "Enabled": m.enabled,
        })

    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        _build_members_text(group_name, members_raw, page),
        parse_mode="HTML",
        reply_markup=_build_members_kb(group_name, members_raw, page),
    )


# ── Add user to group (via navigation) ─────────────────────────


@router.callback_query(F.data.regexp(r"^grpa:[a-f0-9]{8}$"))
async def callback_group_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Start FSM to add a user to a group."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    group_name = _resolve_group_name(data, hash8)
    if not group_name:
        await callback.answer("Группа не найдена в кэше.", show_alert=True)
        return

    await state.update_data(grp_action="add", grp_target=group_name)
    await state.set_state(GroupActionFSM.selecting_user)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Отмена", callback_data="grp_no")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Добавление в группу <b>{_esc(group_name)}</b>\n\n"
        "Введите логин пользователя:",
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── Remove user from group (via navigation) ────────────────────


@router.callback_query(F.data.regexp(r"^grpr:[a-f0-9]{8}$"))
async def callback_group_remove_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Start FSM to remove a user from a group."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    group_name = _resolve_group_name(data, hash8)
    if not group_name:
        await callback.answer("Группа не найдена в кэше.", show_alert=True)
        return

    await state.update_data(grp_action="remove", grp_target=group_name)
    await state.set_state(GroupActionFSM.selecting_user)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Отмена", callback_data="grp_no")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Удаление из группы <b>{_esc(group_name)}</b>\n\n"
        "Введите логин пользователя:",
        parse_mode="HTML",
        reply_markup=kb,
    )


# ── FSM: user entered login ────────────────────────────────────


@router.message(GroupActionFSM.selecting_user)
async def fsm_selecting_user(message: Message, state: FSMContext) -> None:
    """Validate username and ask for confirmation."""
    username = (message.text or "").strip()

    if username.startswith("/"):
        if username.lower() == "/cancel":
            await state.set_state(None)
            await message.answer("Операция отменена.")
            return
        # Ignore other commands during FSM
        return

    if not validate_username(username):
        await message.answer(
            "Некорректный логин. Допустимы: латинские буквы, цифры, точка, дефис, подчёркивание.\n"
            "Попробуйте ещё раз или /cancel для отмены.",
        )
        return

    data = await state.get_data()
    action = data.get("grp_action", "add")
    group_name = data.get("grp_target", "?")

    await state.update_data(grp_user=username)
    await state.set_state(GroupActionFSM.confirm_action)

    if action == "add":
        action_text = f"Добавить <code>{_esc(username)}</code> в группу <b>{_esc(group_name)}</b>?"
    else:
        action_text = f"Удалить <code>{_esc(username)}</code> из группы <b>{_esc(group_name)}</b>?"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Подтвердить", callback_data=f"grp_ok:{action}:{username[:20]}"),
            InlineKeyboardButton(text="Отмена", callback_data="grp_no"),
        ],
    ])
    await message.answer(action_text, parse_mode="HTML", reply_markup=kb)


# ── Edit group description (via navigation) ───────────────────


@router.callback_query(F.data.regexp(r"^grpd:[a-f0-9]{8}$"))
async def callback_group_desc_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Start FSM to edit group description."""
    hash8 = (callback.data or "").split(":")[1]
    await callback.answer()

    data = await state.get_data()
    group_name = _resolve_group_name(data, hash8)
    if not group_name:
        await callback.answer("Группа не найдена в кэше.", show_alert=True)
        return

    await state.update_data(grp_target=group_name)
    await state.set_state(GroupActionFSM.editing_description)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Отмена", callback_data="grp_no")],
    ])
    await safe_edit_text(callback.message,   # type: ignore[union-attr]
        f"Редактирование описания группы <b>{_esc(group_name)}</b>\n\n"
        "Введите новое описание (или /cancel для отмены):",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.message(GroupActionFSM.editing_description)
async def fsm_editing_description(message: Message, state: FSMContext) -> None:
    """Handle description text input."""
    text = (message.text or "").strip()

    if text.startswith("/"):
        if text.lower() == "/cancel":
            await state.set_state(None)
            await message.answer("Операция отменена.")
        return

    if not text or len(text) > 1024:
        await message.answer(
            "Описание должно быть от 1 до 1024 символов. Попробуйте ещё раз или /cancel для отмены.",
        )
        return

    data = await state.get_data()
    domain = data.get("domain")
    group_name = data.get("grp_target")

    if not group_name:
        await state.set_state(None)
        await message.answer("Ошибка: данные сессии утеряны.")
        return

    await state.set_state(None)

    result = await ad.set_group_description(group_name, text, server=domain)
    if result.success:
        from bot.services.audit_notifier import notify_admin_action as _notify
        response = format_operation_success(
            f"Описание группы <b>{_esc(group_name)}</b> обновлено",
            f"Описание: {_esc(text)}",
        )
        await _notify(
            message.bot, message.from_user,
            "Изменение описания группы",
            f"Группа: {group_name} | Описание: {text[:100]}",
        )
    else:
        response = format_operation_error("изменение описания", result.error or "Неизвестная ошибка")

    h = _group_hash(group_name)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← К группе", callback_data=f"grpm:{h}:0")],
        [InlineKeyboardButton(text="← К списку групп", callback_data="grps:0")],
    ])
    await message.answer(response, parse_mode="HTML", reply_markup=kb)


# ── FSM: confirm action ────────────────────────────────────────


@router.callback_query(F.data.regexp(r"^grp_ok:(add|remove):.+$"))
async def callback_group_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Execute the confirmed add/remove action."""
    parts = (callback.data or "").split(":", 2)
    action = parts[1]
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    group_name = data.get("grp_target")
    username = data.get("grp_user")

    if not group_name or not username:
        await safe_edit_text(callback.message, "Ошибка: данные сессии утеряны.")  # type: ignore[union-attr]
        await state.set_state(None)
        return

    if action == "add":
        result = await ad.add_to_group(username, group_name, server=domain)
        if result.success:
            text = format_operation_success(
                f"Пользователь <code>{_esc(username)}</code> добавлен в группу <b>{_esc(group_name)}</b>",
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
            text = format_operation_error("добавление в группу", result.error or "Неизвестная ошибка")
            await log_user_action(
                callback.from_user.id,
                callback.from_user.full_name,
                "add_to_group",
                f"group={group_name}",
                False,
                result.error,
                target_login=username,
            )
    else:
        result = await ad.remove_from_group(username, group_name, server=domain)
        if result.success:
            text = format_operation_success(
                f"Пользователь <code>{_esc(username)}</code> удалён из группы <b>{_esc(group_name)}</b>",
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
            text = format_operation_error("удаление из группы", result.error or "Неизвестная ошибка")
            await log_user_action(
                callback.from_user.id,
                callback.from_user.full_name,
                "remove_from_group",
                f"group={group_name}",
                False,
                result.error,
                target_login=username,
            )

    await state.set_state(None)

    # Back to group button
    h = _group_hash(group_name)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← К группе", callback_data=f"grpm:{h}:0")],
        [InlineKeyboardButton(text="← К списку групп", callback_data="grps:0")],
    ])
    await safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=kb)  # type: ignore[union-attr]


# ── Cancel FSM ──────────────────────────────────────────────────


@router.callback_query(F.data == "grp_no")
async def callback_group_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Cancel group action FSM."""
    await callback.answer("Операция отменена.")
    await state.set_state(None)

    data = await state.get_data()
    group_name = data.get("grp_target")

    if group_name:
        h = _group_hash(group_name)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← К группе", callback_data=f"grpm:{h}:0")],
            [InlineKeyboardButton(text="← К списку групп", callback_data="grps:0")],
        ])
        await safe_edit_text(callback.message,   # type: ignore[union-attr]
            "Операция отменена.",
            reply_markup=kb,
        )
    else:
        await safe_edit_text(callback.message, "Операция отменена.")  # type: ignore[union-attr]


# ── Noop callback (page indicator button) ───────────────────────


@router.callback_query(F.data == "noop")
async def callback_noop(callback: CallbackQuery) -> None:
    """Do nothing — used for page indicator buttons."""
    await callback.answer()


# ── /addtogroup (direct command) ────────────────────────────────


@router.message(Command("addtogroup"))
async def cmd_add_to_group(message: Message, command: CommandObject, state: FSMContext) -> None:
    """
    Usage: /addtogroup <username> <groupname>
    """
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    args = (command.args or "").strip().split()
    if len(args) != 2:
        await message.answer(
            "Использование: <code>/addtogroup &lt;логин&gt; &lt;группа&gt;</code>\n"
            "Пример: <code>/addtogroup ivanov.i IT-Support</code>",
            parse_mode="HTML",
        )
        return

    username, group_name = args
    result = await ad.add_to_group(username, group_name, server=domain)
    if result.success:
        await message.answer(
            format_operation_success(
                f"Пользователь <code>{username}</code> добавлен в группу <code>{group_name}</code>",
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


# ── /removefromgroup (with confirmation) ────────────────────────


@router.message(Command("removefromgroup"))
async def cmd_remove_from_group(message: Message, command: CommandObject, state: FSMContext) -> None:
    """
    Usage: /removefromgroup <username> <groupname>

    Asks for confirmation before executing.
    """
    domain = await require_domain(message, state, allow_all=False)
    if not domain:
        return

    args = (command.args or "").strip().split()
    if len(args) != 2:
        await message.answer(
            "Использование: <code>/removefromgroup &lt;логин&gt; &lt;группа&gt;</code>\n"
            "Пример: <code>/removefromgroup ivanov.i IT-Support</code>",
            parse_mode="HTML",
        )
        return

    username, group_name = args
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Подтвердить удаление",
                    callback_data=f"rmgroup:{username}:{group_name}",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="cancel",
                ),
            ],
        ]
    )
    await message.answer(
        f"Удалить пользователя <code>{username}</code> из группы "
        f"<code>{group_name}</code>?",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("rmgroup:"))
async def callback_remove_from_group(callback: CallbackQuery, state: FSMContext) -> None:
    """Process confirmed group removal."""
    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        await callback.answer("Неверный запрос.", show_alert=True)
        return

    _, username, group_name = parts
    await callback.answer()

    data = await state.get_data()
    domain = data.get("domain")
    result = await ad.remove_from_group(username, group_name, server=domain)
    if result.success:
        text = format_operation_success(
            f"Пользователь <code>{username}</code> удалён из группы "
            f"<code>{group_name}</code>",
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
        text = format_operation_error(
            "удаление из группы", result.error or "Неизвестная ошибка",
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

    await safe_edit_text(callback.message, text, parse_mode="HTML")  # type: ignore[union-attr]


# ── /groupmembers (direct command) ─────────────────────────────


@router.message(Command("groupmembers"))
async def cmd_group_members(message: Message, command: CommandObject, state: FSMContext) -> None:
    """
    Usage: /groupmembers <groupname>
    """
    domain = await require_domain(message, state)
    if not domain:
        return

    group_name = (command.args or "").strip()
    if not group_name:
        await message.answer(
            "Использование: <code>/groupmembers &lt;группа&gt;</code>\n"
            "Пример: <code>/groupmembers IT-Support</code>",
            parse_mode="HTML",
        )
        return

    wait_msg = await message.answer("Загрузка участников группы...")

    group, error = await ad.get_group_members(group_name, server=domain)
    if error:
        await safe_edit_text(wait_msg, 
            format_operation_error("group members", error),
            parse_mode="HTML",
        )
        return

    assert group is not None

    # Cache group name for navigation
    await state.update_data(
        groups_cache={**((await state.get_data()).get("groups_cache", {})), _group_hash(group_name): group_name},
    )

    members_raw = []
    for m in group.members:
        members_raw.append({
            "SamAccountName": m.sam_account_name,
            "Name": m.name,
            "Enabled": m.enabled,
        })

    await safe_edit_text(wait_msg, 
        _build_members_text(group_name, members_raw, page=0),
        parse_mode="HTML",
        reply_markup=_build_members_kb(group_name, members_raw, page=0),
    )


# ── Generic cancel callback ────────────────────────────────────


@router.callback_query(F.data == "cancel")
async def callback_cancel(callback: CallbackQuery) -> None:
    """Handle cancel button press."""
    await callback.answer("Операция отменена.")
    await safe_edit_text(callback.message, "Операция отменена.")  # type: ignore[union-attr]
