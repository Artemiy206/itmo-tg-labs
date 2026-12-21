"""Общие сценарии бота и эксперимента."""

from app.llm import ModelError, Reply
from app.prompts import PROMPTS, TooLong, build_messages

TEMPERATURES = ("0.0", "0.3", "0.7", "1.0")
HELP = (
    "/city город, страна — выбрать город\n/notifications — настройки уведомлений\n"
    "/briefing_on и /briefing_off — сводка в 08:00\n/trace last — этапы запроса\n"
    "/tools — инструменты и расписание недели\n"
    "/weekly — занятия на неделю\n"
    "/timezone Europe/Moscow — часовой пояс\n/why — последнее решение\n"
    "Я учебный ассистент. Напишите вопрос или выберите режим.\n"
    "/study — объясню программирование\n"
    "/translate — переведу текст, например «На английский: Привет»\n"
    "/quiz — проведу устный опрос по вашей теме\n"
    "/settings — режим, модель и температура\n"
    "/settings 0.7 — изменить температуру\n"
    "/reset — очистить историю\n"
    "/start — показать эту справку\n"
    "Текст получает языковая модель. Не отправляйте пароли и личные данные."
)


class Assistant:
    def __init__(self, storage, client, config):
        self.storage = storage
        self.client = client
        self.config = config

    async def command(self, chat_id, text):
        name, *args = text.strip().split(maxsplit=1)
        name = name.split("@", 1)[0].removeprefix("/")
        if name == "start":
            return HELP
        if name in PROMPTS:
            await self.storage.switch(chat_id, name)
            return f"Включён режим /{name}. История очищена."
        if name == "reset":
            await self.storage.reset(chat_id)
            return "История очищена. Режим и температура сохранены."
        if name == "settings":
            if args:
                if args[0] not in TEMPERATURES:
                    return "Выберите температуру: /settings 0.0, 0.3, 0.7 или 1.0."
                await self.storage.set_temperature(chat_id, float(args[0]))
            profile = await self.storage.profile(chat_id)
            return (
                f"Режим: /{profile.mode}\nМодель: {self.config.llm_model}\n"
                f"Температура: {profile.temperature:.1f}\n"
                "Чтобы изменить, отправьте /settings и значение 0.0, 0.3, 0.7 или 1.0."
            )
        return "Неизвестная команда. Список команд — /start."

    async def ask(self, chat_id, text) -> Reply:
        cfg = self.config
        profile = await self.storage.profile(chat_id)
        history = await self.storage.history(chat_id, cfg.history_messages // 2)
        messages = build_messages(
            profile.mode, history, text, cfg.history_messages, cfg.context_chars
        )
        result = await self.client.complete(messages, profile.temperature)
        await self.storage.save(chat_id, text, result.text)
        return result

    async def answer(self, chat_id, text):
        if not text.strip():
            return "Напишите вопрос текстом."
        if text.lstrip().startswith("/"):
            return await self.command(chat_id, text)
        try:
            return (await self.ask(chat_id, text)).text
        except TooLong:
            return "Запрос слишком длинный. Разделите его на несколько сообщений."
        except ModelError as error:
            return str(error)
