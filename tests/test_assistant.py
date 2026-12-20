from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update, User

from app.assistant import HELP, Assistant
from app.config import ConfigError, Settings
from app.handlers.chat import chunks, make_router
from app.llm import Client, ModelError, Reply, decode_reply
from app.prompts import EXAMPLES, PROMPTS, build_messages
from app.storage import Profile
from scripts.experiment import assess

CONFIG = Settings(bot_token="123456:example", postgres_password="fake", llm_model="student")


class Memory:
    def __init__(self):
        self.profiles = defaultdict(Profile)
        self.turns = defaultdict(list)

    async def profile(self, chat):
        return self.profiles[chat]

    async def reset(self, chat):
        self.turns.pop(chat, None)

    async def switch(self, chat, mode):
        self.profiles[chat] = replace(self.profiles[chat], mode=mode)
        await self.reset(chat)

    async def set_temperature(self, chat, value):
        self.profiles[chat] = replace(self.profiles[chat], temperature=value)

    async def save(self, chat, question, answer):
        self.turns[chat].append((question, answer))

    async def history(self, chat, limit):
        return self.turns[chat][-limit:]


@pytest.fixture
def assistant():
    client = AsyncMock()
    client.complete.return_value = Reply("Ответ")
    return Assistant(Memory(), client, CONFIG)


async def test_history_roles_and_isolation(assistant):
    await assistant.answer(1, "Первый")
    await assistant.answer(2, "Чужой")
    result = await assistant.answer(1, "Ещё")
    assert result == "Ответ"
    assistant.client.complete.assert_awaited_with(
        [
            {"role": "system", "content": PROMPTS["study"]},
            {"role": "user", "content": "Первый"},
            {"role": "assistant", "content": "Ответ"},
            {"role": "user", "content": "Ещё"},
        ],
        0.3,
    )
    assert assistant.storage.turns[2] == [("Чужой", "Ответ")]


@pytest.mark.parametrize(("count", "space"), [(4, 1000), (12, 4), (5, 6)])
def test_context_keeps_newest_complete_pairs(count, space):
    history = [("1", "a"), ("2", "b"), ("3", "c")]
    limit = len(PROMPTS["study"]) + len("новый") + space
    result = build_messages("study", history, "новый", count, limit)
    assert [m["content"] for m in result] == [PROMPTS["study"], "2", "b", "3", "c", "новый"]
    assert sum(len(m["content"]) for m in result) <= limit


async def test_context_does_not_skip_large_recent_turn(assistant):
    assistant.config = replace(CONFIG, context_chars=512)
    await assistant.storage.save(1, "a", "b")
    await assistant.storage.save(1, "big", "c" * 512)
    await assistant.answer(1, "test")
    assert len(assistant.client.complete.await_args.args[0]) == 2
    assert await assistant.answer(1, "a" * 513) == (
        "Запрос слишком длинный. Разделите его на несколько сообщений."
    )
    assert assistant.client.complete.await_count == 1


async def test_mode_switch_and_examples(assistant):
    await assistant.answer(1, "Привет")
    result = await assistant.answer(1, "/translate")
    assert result == "Включён режим /translate. История очищена."
    assert await assistant.storage.profile(1) == Profile("translate", 0.3)
    assert not assistant.storage.turns[1]
    assert assistant.client.complete.await_count == 1
    await assistant.answer(1, "На английский: дом")
    messages, temp = assistant.client.complete.await_args.args
    assert temp == 0.3
    assert messages[0] == {"role": "system", "content": PROMPTS["translate"]}
    assert [m["role"] for m in messages[1:-1]] == ["user", "assistant"] * 3
    assert [m["content"] for m in messages[1:-1]] == [
        item for pair in EXAMPLES["translate"] for item in pair
    ]
    assert messages[-1]["content"] == "На английский: дом"


async def test_reset_after_restart(assistant):
    await assistant.answer(1, "/quiz")
    await assistant.answer(1, "/settings 1.0")
    await assistant.answer(1, "Графы")
    await assistant.answer(2, "Python")
    restarted = Assistant(assistant.storage, assistant.client, CONFIG)
    result = await restarted.answer(1, "/reset")
    assert result == "История очищена. Режим и температура сохранены."
    assert not assistant.storage.turns[1]
    assert assistant.storage.turns[2] == [("Python", "Ответ")]
    assert await restarted.storage.profile(1) == Profile("quiz", 1.0)
    assert await restarted.storage.profile(2) == Profile()


@pytest.mark.parametrize("value", ["0.0", "0.3", "0.7", "1.0"])
async def test_settings(assistant, value):
    expected = (
        f"Режим: /study\nМодель: student\nТемпература: {value}\n"
        "Чтобы изменить, отправьте /settings и значение 0.0, 0.3, 0.7 или 1.0."
    )
    assert await assistant.answer(1, f"/settings {value}") == expected
    assert await assistant.answer(1, "/settings") == expected
    assert await assistant.answer(1, "/settings 0.5") == (
        "Выберите температуру: /settings 0.0, 0.3, 0.7 или 1.0."
    )
    assistant.client.complete.assert_not_awaited()
    await assistant.answer(1, "Вопрос")
    assert assistant.client.complete.await_args.args[1] == float(value)


async def test_help_unknown_blank(assistant):
    assert await assistant.answer(1, "/start") == HELP
    assert await assistant.answer(1, " ") == "Напишите вопрос текстом."
    assert await assistant.answer(1, "/other") == "Неизвестная команда. Список команд — /start."
    assistant.client.complete.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "data", "expected"),
    [
        (403, {}, "Сервис модели недоступен. Попробуйте позже."),
        (500, {}, "Сервис модели недоступен. Попробуйте позже."),
        (200, {"choices": []}, "Модель не вернула текст. Попробуйте ещё раз."),
        (
            200,
            {"choices": [{"message": {"content": " "}}]},
            "Модель не вернула текст. Попробуйте ещё раз.",
        ),
        (200, TimeoutError("private"), "Модель не успела ответить. Попробуйте ещё раз."),
        (200, ConnectionError("private"), "Сервис модели недоступен. Попробуйте позже."),
    ],
)
async def test_failed_calls_not_saved(assistant, status, data, expected, caplog):
    session = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.status = status
    if isinstance(data, Exception):
        response.json.side_effect = data
    else:
        response.json.return_value = data
    assistant.client = Client(session, CONFIG)
    with caplog.at_level("INFO"):
        result = await assistant.answer(1, "personal-data")
    assert result == expected
    assert not assistant.storage.turns[1]
    assert "model=student" in caplog.text and "elapsed_ms=" in caplog.text
    assert "personal-data" not in caplog.text and "private" not in caplog.text
    assert PROMPTS["study"] not in caplog.text


async def test_client_request_and_usage():
    session = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.status = 200
    response.json.return_value = {
        "choices": [{"message": {"content": "Да"}, "finish_reason": "stop"}],
        "usage": {"total_tokens": 25},
    }
    cfg = replace(CONFIG, llm_base_url="https://example.org/v1", llm_api_key="example")
    messages = [{"role": "user", "content": "Вопрос"}]
    result = await Client(session, cfg).complete(messages, 0.7)
    assert result == Reply("Да", {"total_tokens": 25})
    assert session.post.call_args.args == ("https://example.org/v1/chat/completions",)
    assert session.post.call_args.kwargs["json"] == {
        "model": "student",
        "temperature": 0.7,
        "max_tokens": 1024,
        "messages": messages,
    }


def test_truncated_reply():
    with pytest.raises(ModelError, match="оборвался"):
        decode_reply({"choices": [{"finish_reason": "length", "message": {"content": "…"}}]})


async def feed(assistant, chat_type="private", text="Тест"):
    bot = Bot(CONFIG.bot_token)
    bot.session = AsyncMock()
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router())
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=1, type=chat_type),
        from_user=User(id=1, is_bot=False, first_name="Student"),
        text=text,
    )
    await dispatcher.feed_update(bot, Update(update_id=1, message=message), assistant=assistant)
    return [c.args[1] for c in bot.session.call_args_list if isinstance(c.args[1], SendMessage)]


async def test_long_reply_through_telegram(assistant):
    answer = "а" * 4096 + "б" * 4096 + "<end>"
    assistant.client.complete.return_value = Reply(answer)
    sent = await feed(assistant)
    assert [m.text for m in sent] == ["а" * 4096, "б" * 4096, "<end>"]
    assert all(m.parse_mode is None for m in sent)
    assert list(chunks("🙂" * 2049)) == ["🙂" * 2048, "🙂"]


async def test_chat_filters_and_command(assistant):
    assert not await feed(assistant, "group")
    assert not await feed(assistant, text=None)
    assert [m.text for m in await feed(assistant, text="/start")] == [HELP]
    assistant.client.complete.assert_not_awaited()


@pytest.mark.parametrize("key", ["LLM_MODEL", "LLM_API_KEY", "LLM_BASE_URL", "CONTEXT_CHARS"])
def test_safe_config(tmp_path, key):
    values = {
        "BOT_TOKEN": CONFIG.bot_token,
        "POSTGRES_PASSWORD": "fake",
        "LLM_BASE_URL": "https://example.org/v1",
        "LLM_API_KEY": "private",
        "LLM_MODEL": "test",
    }
    values[key] = "12" if key == "CONTEXT_CHARS" else ""
    with pytest.raises(ConfigError, match=key) as error:
        Settings.load(tmp_path / "empty", environ=values)
    assert "private" not in str(error.value)


def test_experiment_format():
    assert assess("Идея: FIFO\nПример: очередь")[0]
    assert not assess("Идея: FIFO")[0]


async def test_local_cli_strips_terminal_marker(monkeypatch, tmp_path):
    import subprocess

    from scripts.local_experiment import LocalModel, valid

    run = MagicMock(
        return_value=subprocess.CompletedProcess(
            [], 0, stdout="Go! [end of text]\n", stderr="prompt eval time = 109 ms / 177 tokens"
        )
    )
    monkeypatch.setattr(subprocess, "run", run)
    reply = await LocalModel(tmp_path / "fake.gguf").complete(
        [{"role": "user", "content": "На английский: Поехали!"}], 0.3
    )
    assert reply.text == "Go!" and reply.usage["prompt"] == 177
    assert valid("Let's go!") and valid("Go!") and not valid("Go! [end of text]")


async def test_cli_series_has_clean_history(tmp_path, monkeypatch):
    import json

    from scripts import local_experiment as experiment

    monkeypatch.chdir(tmp_path)
    complete = AsyncMock(return_value=Reply("Go!"))
    monkeypatch.setattr(experiment.LocalModel, "complete", complete)
    await experiment.main(tmp_path / "demo.gguf")
    data = next(tmp_path.rglob("responses.jsonl")).read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in data]
    assert len(rows) == 14
    assert [r["temperature"] for r in rows[:12]] == [
        t for t in ("0.0", "0.3", "0.7", "1.0") for _ in range(3)
    ]
    first = complete.await_args_list[0].args[0]
    assert all(call.args[0] == first for call in complete.await_args_list[:12])
    assert len(first) == 8
    assert rows[-2]["prompt"] == experiment.WEAK
    assert rows[-1]["prompt"] == PROMPTS["translate"]


async def test_quiz_is_not_study(assistant):
    assert await assistant.answer(7, "/quiz") == "Включён режим /quiz. История очищена."
    await assistant.answer(7, "Очереди")
    assert assistant.client.complete.await_args.args[0] == [
        {"role": "system", "content": PROMPTS["quiz"]},
        {"role": "user", "content": "Очереди"},
    ]


async def test_concurrent_reset_waits_for_question(assistant):
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return Reply("Ответ")

    assistant.client.complete.side_effect = delayed
    bot = Bot(CONFIG.bot_token)
    bot.session = AsyncMock()
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router())

    async def post(number, text):
        msg = Message(
            message_id=number, date=datetime.now(UTC), chat=Chat(id=1, type="private"), text=text
        )
        await dispatcher.feed_update(
            bot, Update(update_id=number, message=msg), assistant=assistant
        )

    async with asyncio.timeout(5):
        question = asyncio.create_task(post(1, "Вопрос"))
        await started.wait()
        reset = asyncio.create_task(post(2, "/reset"))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(question, reset)
    assert not assistant.storage.turns[1]
    assert [
        c.args[1].text for c in bot.session.call_args_list if isinstance(c.args[1], SendMessage)
    ] == [
        "Ответ",
        "История очищена. Режим и температура сохранены.",
    ]
