"""LAB2_TEST_DB=1 запускает проверку в одноразовой схеме настроенной БД."""

import asyncio
import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest

from app.agent.service import Agent, Approval, Event
from app.agent.store import MIGRATION, Store
from app.config import Settings
from app.mcp.client import Bridge, connect
from app.mcp.contracts import Fault
from app.storage import Storage


@pytest.mark.skipif(os.getenv("LAB2_TEST_DB") != "1", reason="Нужна PostgreSQL и LAB2_TEST_DB=1")
async def test_real_concurrent_confirmation():
    cfg = Settings.load(
        environ={
            **os.environ,
            "BOT_TOKEN": "123:test",
            "LLM_BASE_URL": "https://example.org/v1",
            "LLM_MODEL": "test",
            "LLM_API_KEY": "test",
            "TELEGRAM_PROXY_URL": "",
            "SCHEDULE_PATH": "",
            "SCHEDULE_ZONE": "Europe/Moscow",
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
    schema = "test_" + uuid4().hex
    await conn.execute("CREATE SCHEMA " + schema)
    params["server_settings"] = {"search_path": schema}
    try:
        async with asyncpg.create_pool(**params, min_size=1, max_size=5) as pool:
            await pool.execute(MIGRATION)
            await pool.execute(MIGRATION)
            db = Store(pool)
            tz = "Europe/Moscow"
            await db.timezone(10, tz)
            args = {"text": "Сдать отчёт", "remind_at": "2099-10-12T11:00:00+03:00"}
            keys = await asyncio.gather(*(db.prepare(10, 55, args, tz) for _ in range(5)))
            key = keys[0]
            assert (
                len(set(keys)) == 1 and await pool.fetchval("SELECT count(*) FROM proposals") == 1
            )
            assert await pool.fetchval("SELECT count(*) FROM reminders") == 0
            with pytest.raises(Fault):
                await db.pending(11, key, cancel=True)
            with pytest.raises(Fault):
                await db.commit(11, key, args)
            with pytest.raises(Fault):
                await db.commit(10, key, {**args, "text": "Другое"})
            async with connect(Bridge(), cfg, db=params) as mcp:
                assert len(mcp.tools) == 4 and len(await mcp.week()) == 7
                with pytest.raises(Fault):
                    await mcp.call("add_reminder", args, owner=11, key=key)
                results = await asyncio.gather(
                    *(mcp.call("add_reminder", args, owner=10, key=key) for _ in range(2))
                )
                assert sorted(r["created"] for r in results) == [False, True]
                assert results[0]["id"] == results[1]["id"] and results[0]["timezone"] == tz
            assert await pool.fetchval("SELECT count(*) FROM reminders") == 1
            with pytest.raises(Fault):
                await db.prepare(10, 55, args, tz)
            with pytest.raises(Fault):
                await db.pending(10, key)
            first = await db.prepare(10, 56, args, tz)
            second = await db.prepare(10, 57, {**args, "text": "Другое"}, tz)
            with pytest.raises(Fault):
                await db.pending(10, first)
            await db.pending(10, second, cancel=True)
            with pytest.raises(Fault):
                await db.pending(10, second)
            third = await db.prepare(10, 58, args, tz)
            await pool.execute("UPDATE proposals SET expires=clock_timestamp() WHERE id=$1", third)
            with pytest.raises(Fault):
                await db.pending(10, third)
            assert await pool.fetchval("SELECT count(*) FROM reminders") == 1
            await db.record(10, Event(datetime.now(UTC), action="тест"), 50)
            assert (await db.latest(10))["duration_ms"] == 50 and await db.latest(11) is None
            assert await db.timezone(10) == tz and await db.timezone(11) is None
            new = await db.prepare(10, 59, args, tz)
            concurrent = await asyncio.gather(*(db.commit(10, new, args) for _ in range(4)))
            assert sum(r["created"] for r in concurrent) == 1
            assert len({r["id"] for r in concurrent}) == 1
            assert await pool.fetchval("SELECT count(*) FROM reminders") == 2
            async with connect(Bridge(), cfg, db=params) as mcp:
                storage = Storage(pool)
                await storage.initialize()
                model = AsyncMock()
                agent = Agent(storage, model, replace(cfg, local_router=False), db, mcp)
                assert "get_schedule" in await agent.process(20, "/tools", 1)
                assert tz in await agent.process(20, "/timezone " + tz, 2)
                model.complete.return_value = {
                    "tool_calls": [
                        {
                            "id": "a",
                            "type": "function",
                            "function": {"name": "add_reminder", "arguments": json.dumps(args)},
                        }
                    ]
                }
                text = "Напомни 12 октября 2099 в 11:00 сдать отчёт"
                approvals = await asyncio.gather(*(agent.process(20, text, 3) for _ in range(2)))
                assert isinstance(approvals[0], Approval) and approvals[0] == approvals[1]
                button = "yes:" + str(approvals[0].key)
                assert "недействительно" in await agent.process(21, "", 4, button)
                assert await pool.fetchval("SELECT count(*) FROM reminders WHERE owner=20") == 0
                assert "создано" in await agent.process(20, "", 4, button)
                why = await agent.process(20, "/why", 5)
                assert "add_reminder" in why and tz in why and args["text"] not in why
                assert "недействительно" in await agent.process(20, "", 4, button)
                assert await pool.fetchval("SELECT count(*) FROM reminders WHERE owner=20") == 1
                assert await pool.fetchval("SELECT count(*) FROM proposals WHERE owner=20") == 1
    finally:
        await conn.execute("DROP SCHEMA " + schema + " CASCADE")
        await conn.close()
