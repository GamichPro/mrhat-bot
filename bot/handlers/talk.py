"""
/talk command handler.

Sends a random Mr Hat line from data/talk_lines.txt.
"""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from config.settings import settings
from bot.services.talk_service import get_random_line

router = Router(name="talk")


@router.message(Command("talk"))
async def cmd_talk(message: Message) -> None:
    line = get_random_line()
    if not line:
        await message.answer("Пока нет заготовок. Добавьте строки в data/talk_lines.txt")
        return

    channel_id = settings.bot.tegridy_farms_channel_id
    if channel_id and channel_id != 0:
        if message.chat.id != channel_id:
            await message.bot.send_message(channel_id, line)
            await message.answer(f"Отправил в канал.\n\n{line}")
            return

    await message.answer(line)
