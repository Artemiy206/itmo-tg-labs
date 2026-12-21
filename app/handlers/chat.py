import asyncio
import logging
from weakref import WeakValueDictionary

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.chat_action import ChatActionSender

from app.agent.service import Agent, Approval
from app.assistant import Assistant

logger = logging.getLogger(__name__)


def chunks(text):
    # Считаем кодовые единицы UTF-16 с запасом для эмодзи, не разрезая символ.
    start = used = 0
    for index, char in enumerate(text):
        size = 2 if ord(char) > 65535 else 1
        if used + size > 4096:
            yield text[start:index]
            start, used = index, 0
        used += size
    if start < len(text):
        yield text[start:]


def make_router():
    router = Router(name="student")
    locks = WeakValueDictionary()

    @router.message(F.chat.type == "private", F.text)
    async def handle(message: Message, bot: Bot, assistant: Assistant):
        chat_id = message.chat.id
        # До отправки последней части следующий запрос этого чата ждёт.
        lock = locks.setdefault(chat_id, asyncio.Lock())
        async with lock:
            try:
                async with ChatActionSender.typing(bot=bot, chat_id=chat_id, initial_sleep=0.6):
                    if isinstance(assistant, Agent):
                        if not message.from_user or message.from_user.id != chat_id:
                            return
                        result = await assistant.process(chat_id, message.text, message.message_id)
                    else:
                        result = await assistant.answer(chat_id, message.text)
            except Exception as exc:
                logger.error("Ошибка обработки: %s", type(exc).__name__)
                result = "Не удалось обработать сообщение. Попробуйте позже."
            if isinstance(result, Approval):
                buttons = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text="Подтвердить", callback_data=f"yes:{result.key}"
                            ),
                            InlineKeyboardButton(text="Отменить", callback_data=f"no:{result.key}"),
                        ]
                    ]
                )
                await message.answer(result.text, parse_mode=None, reply_markup=buttons)
                return
            for part in chunks(result):
                await message.answer(part, parse_mode=None)

    @router.callback_query(F.data.startswith("yes:") | F.data.startswith("no:"))
    async def approval(query: CallbackQuery, assistant: Agent):
        owner = query.from_user.id
        if (
            not isinstance(query.message, Message)
            or query.message.chat.type != "private"
            or query.message.chat.id != owner
        ):
            await query.answer("Эта кнопка недоступна.", show_alert=True)
            return
        await query.answer()
        async with locks.setdefault(owner, asyncio.Lock()):
            result = await assistant.process(owner, "", query.message.message_id, query.data)
            for part in chunks(result):
                await query.message.answer(part, parse_mode=None)

    return router
