import asyncio
import json
import logging
import secrets
import sys
from contextlib import asynccontextmanager
from datetime import date, timedelta

from jsonschema import validate
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

from app.mcp.contracts import CATALOG, INPUT, OUTPUT, WEEK, Catalog, Fault

log = logging.getLogger(__name__)
OFFLINE = "Инструменты MCP сейчас недоступны. Попробуйте позже."
FAILURES = {
    "weather_http": "Сервис погоды недоступен.",
    "weather_timeout": "Сервис погоды не ответил вовремя.",
    "weather_city": "Уточните название города.",
    "weather_data": "Сервис погоды вернул некорректные данные.",
    "denied": "Подтверждение недействительно, истекло или отменено.",
}


class Bridge:
    def __init__(self):
        self.tools = {}
        self.session = None
        self.resources = set()
        self.grant = secrets.token_urlsafe(32)

    async def discover(self, session):
        async with asyncio.timeout(12):
            init = await session.initialize()
            if init.capabilities.tools is None or init.capabilities.resources is None:
                raise Fault(OFFLINE)
            listing = await session.list_tools()
            resources = await session.list_resources()
        self.resources = {str(r.uri) for r in resources.resources}
        if WEEK not in self.resources:
            raise Fault(OFFLINE)
        self.tools = {
            t.name: t
            for t in listing.tools
            if t.name in INPUT
            and t.outputSchema
            and t.inputSchema == INPUT[t.name].model_json_schema()
            and t.outputSchema == OUTPUT[t.name].model_json_schema()
            and t.annotations
            and t.annotations.readOnlyHint == (t.name != "add_reminder")
        }
        self.session = session

    async def ping(self):
        if not self.session:
            raise Fault(OFFLINE)
        try:
            async with asyncio.timeout(3):
                await self.session.send_ping()
        except Exception as e:
            self.tools.clear()
            raise Fault(OFFLINE) from e

    async def catalog(self):
        if CATALOG not in self.resources:
            raise Fault(OFFLINE)
        try:
            async with asyncio.timeout(6):
                result = await self.session.read_resource(AnyUrl(CATALOG))
                return Catalog.model_validate_json(result.contents[0].text)
        except Exception as e:
            raise Fault("Каталог недоступен.") from e

    async def week(self):
        if WEEK not in self.resources:
            raise Fault(OFFLINE)
        try:
            async with asyncio.timeout(6):
                result = await self.session.read_resource(AnyUrl(WEEK))
            values = json.loads(result.contents[0].text)
            if len(values) != 7:
                raise ValueError
            monday = date.fromisoformat(next(iter(values)))
            if monday.weekday() or list(values) != [
                (monday + timedelta(days=i)).isoformat() for i in range(7)
            ]:
                raise ValueError
            return [
                OUTPUT["get_schedule"](date=k, lessons=v).model_dump() for k, v in values.items()
            ]
        except Exception as e:
            raise Fault("Не удалось прочитать расписание недели.") from e

    async def call(self, name, args, *, owner=None, key=None, location=None):
        tool = self.tools.get(name)
        if not tool:
            raise Fault(OFFLINE)
        meta = {"location": location.model_dump(), "grant": self.grant} if location else None
        if name == "add_reminder":
            if not owner or not key:
                raise Fault("Нужно подтверждение.")
            meta = {"owner": owner, "action": str(key), "grant": self.grant}
        try:
            validate(args, tool.inputSchema)
            async with asyncio.timeout(22):
                result = await self.session.call_tool(name, args, meta=meta)
            if result.isError:
                code = getattr(result.content[0], "text", "") if result.content else ""
                raise Fault(FAILURES.get(code, "Инструмент отклонил запрос. Уточните данные."))
            validate(result.structuredContent, tool.outputSchema)
            return OUTPUT[name].model_validate(result.structuredContent).model_dump()
        except Fault:
            raise
        except Exception as e:
            if isinstance(e, (TimeoutError, ConnectionError, EOFError)) or type(e).__name__ in {
                "ClosedResourceError",
                "BrokenResourceError",
                "McpError",
            }:
                self.tools.clear()
                raise Fault(OFFLINE) from e
            raise Fault("Не удалось проверить результат инструмента.") from e


@asynccontextmanager
async def connect(bridge, config=None, *, db=None):
    env = {}
    if config:
        db = db or dict(
            host=config.postgres_host,
            port=config.postgres_port,
            user=config.postgres_user,
            password=config.postgres_password,
            database=config.postgres_db,
        )
        env = {
            "ITMO_MCP_GRANT": bridge.grant,
            "ITMO_MCP_DB": json.dumps(db),
            "SCHEDULE_PATH": config.schedule_path,
            "SCHEDULE_ZONE": config.schedule_zone,
        }
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp.server"], env=env)
    async with (
        stdio_client(params) as streams,
        ClientSession(*streams, read_timeout_seconds=timedelta(seconds=24)) as session,
    ):
        await bridge.discover(session)
        yield bridge


async def supervise(bridge, cfg, ready):
    while True:
        try:
            async with connect(bridge, cfg):
                ready.set()
                while bridge.tools:
                    await asyncio.sleep(15)
                    await bridge.ping()
        except Exception as e:
            while isinstance(e, BaseExceptionGroup):
                e = e.exceptions[0]
            log.warning("MCP connection failed: %s", type(e).__name__)
        finally:
            bridge.session = None
            bridge.tools = {}
            bridge.resources = set()
            ready.set()
        await asyncio.sleep(10)
