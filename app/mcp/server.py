"""MCP stdio. Без приватного контекста дочернего процесса разрешено только чтение."""

import asyncio
import json
import logging
import os
import secrets
from datetime import UTC, datetime
from uuid import UUID

import aiohttp
import asyncpg
from mcp import types
from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from pydantic import AnyUrl

from app.agent.store import Store
from app.mcp.contracts import CATALOG, DESCRIPTIONS, INPUT, OUTPUT, WEEK, Fault, Location
from app.mcp.materials import catalog_data, search
from app.mcp.services import DEFAULT, schedule, timetable, weather, week


def catalog():
    return [
        types.Tool(
            name=name,
            description=DESCRIPTIONS[name],
            inputSchema=model.model_json_schema(),
            outputSchema=OUTPUT[name].model_json_schema(),
            annotations=types.ToolAnnotations(
                readOnlyHint=name != "add_reminder",
                idempotentHint=True,
                destructiveHint=False,
                openWorldHint=name == "get_weather",
            ),
        )
        for name, model in INPUT.items()
    ]


def make_server(days, tz, session, store=None, capability=None, clock=lambda: datetime.now(UTC)):
    server = Server("itmo-study")

    @server.list_tools()
    async def tools():
        return catalog()

    @server.list_resources()
    async def resources():
        return [
            types.Resource(
                uri=AnyUrl(CATALOG), name="Учебные материалы", mimeType="application/json"
            ),
            types.Resource(
                uri=AnyUrl(WEEK), name="Расписание текущей недели", mimeType="application/json"
            ),
        ]

    @server.read_resource()
    async def read(uri):
        if str(uri) == CATALOG:
            return [
                ReadResourceContents(
                    content=catalog_data().model_dump_json(), mime_type="application/json"
                )
            ]
        if str(uri) != WEEK:
            raise ValueError("unknown resource")
        return [
            ReadResourceContents(
                content=json.dumps(week(days, clock(), tz), ensure_ascii=False),
                mime_type="application/json",
            )
        ]

    @server.call_tool()
    async def call(name, arguments):
        try:
            parsed = INPUT[name].model_validate(arguments)
            if name == "search_materials":
                return search(parsed)
            if name == "get_schedule":
                return schedule(days, parsed.date)
            if name == "get_weather":
                ctx = server.request_context.meta
                info = ctx.model_dump() if ctx else {}
                location = None
                if "location" in info:
                    if not capability or not secrets.compare_digest(
                        capability, info.get("grant", "")
                    ):
                        raise Fault("denied")
                    location = Location.model_validate(info["location"])
                    if location.city != parsed.city:
                        raise Fault("denied")
                return await weather(session, parsed.city, location=location)
            ctx = server.request_context.meta
            meta = ctx.model_dump() if ctx else {}
            if (
                not store
                or not capability
                or not secrets.compare_digest(capability, meta.get("grant", ""))
            ):
                raise Fault("denied")
            owner = meta.get("owner")
            if type(owner) is not int or owner <= 0:
                raise Fault("denied")
            return await store.commit(owner, UUID(meta["action"]), parsed.model_dump())
        except Fault as e:
            code = str(e) if str(e).startswith("weather_") else "denied"
        except Exception:
            code = "failed"
        return types.CallToolResult(
            isError=True, content=[types.TextContent(type="text", text=code)]
        )

    return server


async def main():
    logging.disable(logging.CRITICAL)
    days = timetable(os.getenv("SCHEDULE_PATH") or DEFAULT)
    grant = os.environ.pop("ITMO_MCP_GRANT", None)
    pool = None
    if grant:
        pool = await asyncpg.create_pool(
            **json.loads(os.environ.pop("ITMO_MCP_DB")), min_size=1, max_size=3, command_timeout=8
        )
    try:
        async with aiohttp.ClientSession() as session, stdio_server() as (reader, writer):
            server = make_server(
                days,
                os.getenv("SCHEDULE_ZONE", "Europe/Moscow"),
                session,
                Store(pool) if pool else None,
                grant,
            )
            await server.run(reader, writer, server.create_initialization_options())
    finally:
        if pool:
            await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
