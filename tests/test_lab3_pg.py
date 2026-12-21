"""LAB3_TEST_DB=1. Отдельная временная схема для каждого сценария."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4
from zoneinfo import ZoneInfo

import asyncpg
import pytest

from app.agent.delivery import Delivery
from app.agent.settings import Preferences
from app.agent.store import MIGRATION, Store
from app.agent.supervisor import Supervisor
from app.agent.trace import show
from app.config import Settings
from app.mcp.client import Bridge, connect
from app.mcp.contracts import Fault, Location, Search
from app.mcp.materials import catalog_data, search
from app.mcp.server import catalog
from app.storage import Storage

pytestmark = pytest.mark.skipif(os.getenv("LAB3_TEST_DB") != "1", reason="LAB3_TEST_DB=1")
START = datetime(2099, 10, 12, 5, tzinfo=UTC)
CITY = Location(city="Омск", country="Россия", region="Область", latitude=55, longitude=73)


@pytest.fixture
async def env():
    cfg = Settings.load(
        environ={
            **os.environ,
            "BOT_TOKEN": "123:test",
            "LLM_API_KEY": "test",
            "LLM_MODEL": "test",
            "LLM_BASE_URL": "https://example.org/v1",
            "TELEGRAM_PROXY_URL": "",
            "SCHEDULE_PATH": "",
            "SCHEDULE_ZONE": "Europe/Moscow",
            "LAB2_LOCAL_ROUTER": "0",
        }
    )
    params = dict(
        host=cfg.postgres_host,
        port=cfg.postgres_port,
        user=cfg.postgres_user,
        password=cfg.postgres_password,
        database=cfg.postgres_db,
    )
    conn = await asyncpg.connect(**params)
    schema = "lab3_" + uuid4().hex
    await conn.execute("CREATE SCHEMA " + schema)
    params["server_settings"] = {"search_path": schema}
    try:
        async with asyncpg.create_pool(**params, min_size=1, max_size=5) as pool:
            await pool.execute(MIGRATION)
            await pool.execute(MIGRATION)
            times = [START]

            def clock():
                return times[0]

            prefs = Preferences(pool, None, clock)
            await prefs.bind(10, 10)
            await Store(pool).timezone(10, "Europe/Moscow")
            yield pool, prefs, times, cfg, params
    finally:
        await conn.execute("DROP SCHEMA " + schema + " CASCADE")
        await conn.close()


async def reminder(pool, when=START):
    db = Store(pool)
    args = {
        "text": "Секретное поручение",
        "remind_at": when.astimezone(ZoneInfo("Europe/Moscow")).isoformat(),
    }
    key = await db.prepare(10, 100, args, "Europe/Moscow", verified=True)
    await db.commit(10, key, args)


async def state(pool):
    return tuple(await pool.fetchrow("SELECT state,attempts FROM outbox"))


async def test_once_and_recovery(env):
    pool, prefs, times, *_ = env
    send = AsyncMock()
    service = Delivery(pool, None, send, prefs.clock)
    await reminder(pool)
    times[0] -= timedelta(seconds=1)
    await service.tick()
    assert await pool.fetchval("SELECT count(*) FROM outbox") == 0
    times[0] = START
    await asyncio.gather(service.prepare(), service.prepare())
    await service.prepare()
    await service.prepare()
    assert await pool.fetchval("SELECT count(*) FROM outbox") == 1
    assert (await service.claim())["state"] == "sending"
    restarted = Delivery(pool, None, send, prefs.clock)
    await restarted.tick()
    send.assert_not_called()
    times[0] += timedelta(seconds=90)
    await asyncio.gather(restarted.tick(), service.tick())
    send.assert_awaited_once()
    assert send.call_args.args[0] == 10 and "задержкой" in send.call_args.args[1]
    assert await state(pool) == ("sent", 1)
    trace = await show(pool, 10, "last")
    assert "Секретное" not in trace and "telegram" in trace
    assert "не найдена" in await show(pool, 11, trace.split()[0])


@pytest.mark.parametrize(
    "errors,status,n",
    [
        ([TimeoutError(), None], "sent", 2),
        ([ValueError()], "failed", 1),
        ([OSError()] * 3, "failed", 3),
    ],
)
async def test_errors(env, errors, status, n):
    pool, prefs, times, *_ = env
    await reminder(pool)
    send = AsyncMock(side_effect=errors)
    for delta in [0, 29, 30, 89, 90, 120]:
        times[0] = START + timedelta(seconds=delta)
        await Delivery(pool, None, send, prefs.clock).tick()
        if delta == 29:
            assert send.await_count == 1
    assert send.await_count == n and await state(pool) == (status, n)


@pytest.mark.parametrize("seconds,expected", [(900, "sent"), (901, "missed")])
async def test_late(env, seconds, expected):
    pool, prefs, times, *_ = env
    await reminder(pool)
    times[0] += timedelta(seconds=seconds)
    send = AsyncMock()
    await Delivery(pool, None, send, prefs.clock).tick()
    assert (await state(pool))[0] == expected and send.await_count == (expected == "sent")


async def enable(prefs):
    prefs.lookup = AsyncMock(return_value=CITY)
    choice = await prefs.command(10, "/city", "Омск, Россия")
    assert (await prefs.profile(10))["location"] is None
    with pytest.raises(Fault):
        await prefs.command(10, "/briefing_on", "")
    await prefs.confirm(10, "cityyes:" + str(choice.key))
    await prefs.command(10, "/briefing_on", "")


async def test_consent(env):
    pool, prefs, times, *_ = env
    send = AsyncMock()
    worker = Delivery(pool, None, send, prefs.clock)
    with pytest.raises(Fault):
        await prefs.bind(10, 11)
    await worker.tick()
    assert await pool.fetchval("SELECT count(*) FROM outbox") == 0
    await enable(prefs)
    await worker.prepare()
    await prefs.command(10, "/briefing_off", "")
    await worker.tick()
    assert await state(pool) == ("cancelled", 0)
    send.assert_not_called()


@pytest.mark.parametrize("seconds", [3600, 3601])
async def test_briefing(env, seconds):
    pool, prefs, times, *_ = env
    await enable(prefs)
    await reminder(pool, START + timedelta(hours=2))
    b = MagicMock()
    b.tools = {t.name: t for t in catalog()}
    b.resources = {"materials://catalog"}
    b.catalog = AsyncMock(return_value=catalog_data())

    async def call(name, args, **kw):
        if name == "get_schedule":
            return dict(date=args["date"], lessons=[])
        if name == "get_weather":
            assert kw["location"] == CITY
            raise Fault("weather_http")
        return search(Search(**args))

    b.call = AsyncMock(side_effect=call)
    send = AsyncMock()
    worker = Delivery(pool, b, send, prefs.clock)
    times[0] += timedelta(seconds=seconds)
    await asyncio.gather(worker.prepare(), worker.prepare())
    await worker.tick()
    await worker.tick()
    assert await pool.fetchval("SELECT count(*) FROM outbox") == 1
    if seconds == 3601:
        assert await state(pool) == ("missed", 0)
        send.assert_not_called()
        return
    send.assert_awaited_once()
    msg = send.call_args.args[1]
    for part in [
        "Занятий нет",
        "Секретное поручение",
        "Источник недоступен",
        "Повторите",
        "Europe/Moscow",
    ]:
        assert part in msg
    assert {c.args[0] for c in b.call.call_args_list} == {
        "get_weather",
        "get_schedule",
        "search_materials",
    }
    b.catalog.side_effect = TimeoutError()
    times[0] += timedelta(days=1)
    await worker.tick()
    assert "Учебный фокус\nПревышено" in send.call_args.args[1]


async def test_real_supervisor(env):
    pool, prefs, times, cfg, params = env
    storage = Storage(pool)
    await storage.initialize()
    model = AsyncMock()
    model.complete.side_effect = [
        {"content": '{"target":"schedule","confidence":1}'},
        {
            "tool_calls": [
                dict(
                    id="a",
                    type="function",
                    function=dict(
                        name="add_reminder",
                        arguments='{"text":"прочитать книгу",'
                        '"remind_at":"2099-10-12T10:00:00+03:00"}',
                    ),
                )
            ]
        },
    ]
    async with connect(Bridge(), cfg, db=params) as b:
        agent = Supervisor(storage, model, cfg, Store(pool), b, prefs.clock)
        answer = await agent.process(10, "Напомни в 10:00 прочитать книгу", 3)
        button = "yes:" + str(answer.key)
        assert "недействительно" in await agent.process(11, "", 4, button)
        assert "создано" in await agent.process(10, "", 4, button)
        trace = await agent.process(10, "/trace last", 5)
        assert "add_reminder" in trace and "прочитать" not in trace
        assert "не найдена" in await agent.process(11, "/trace " + trace.split()[0], 6)
        assert trace == await agent.process(10, "/trace last", 7)
        print(trace)


async def test_dispatcher(env):
    from aiogram import Bot, Dispatcher
    from aiogram.types import Update

    from app.handlers.chat import make_router
    from app.llm import Client

    pool, prefs, times, cfg, params = env
    storage = Storage(pool)
    await storage.initialize()
    http = MagicMock()
    response = http.post.return_value.__aenter__.return_value
    response.status = 200
    response.json = AsyncMock(
        side_effect=[
            dict(
                choices=[dict(message=dict(content=text), finish_reason="stop")],
                usage=dict(prompt_tokens=31, completion_tokens=8),
            )
            for text in ['{"target":"knowledge","confidence":0.95}', '{"source":"mcp"}']
        ]
    )
    bot = Bot(token="123:test", session=AsyncMock())
    dp = Dispatcher()
    dp.include_router(make_router())
    async with connect(Bridge(), cfg, db=params) as b:
        agent = Supervisor(storage, Client(http, cfg), cfg, Store(pool), b, prefs.clock)
        update = Update.model_validate(
            dict(
                update_id=1,
                message={
                    "message_id": 1,
                    "date": 1234,
                    "from": {"id": 12, "is_bot": False, "first_name": "Тест"},
                    "chat": {"id": 12, "type": "private"},
                    "text": "Назначение MCP по учебным материалам",
                },
            )
        )
        await dp.feed_update(bot, update, assistant=agent)
        trace = await show(pool, 12, "last")
        assert "search_materials" in trace and "telegram" in trace and "llm" in trace
        assert (await prefs.profile(12))["destination_chat_id"] == 12
        assert await pool.fetchval("SELECT sum(input_tokens) FROM spans") == 62
        assert "[mcp]" in bot.session.call_args.args[1].text
        assert "Назначение MCP" not in trace
        print(trace)
