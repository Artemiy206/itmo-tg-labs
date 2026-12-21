"""Независимый клиент SDK без полномочий записи."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl


async def inspect():
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp.server"])
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        print((await client.initialize()).protocolVersion)
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == {
            "search_materials",
            "get_schedule",
            "get_weather",
            "add_reminder",
        }
        for t in tools:
            assert t.outputSchema and t.inputSchema
            print(t.name, list(t.inputSchema["properties"]), list(t.outputSchema["properties"]))
        cat = "materials://catalog"
        assert cat in [str(r.uri) for r in (await client.list_resources()).resources]
        docs = json.loads((await client.read_resource(AnyUrl(cat))).contents[0].text)
        print(cat, [doc["id"] for doc in docs["documents"]])
        hits = await client.call_tool("search_materials", {"query": "идемпотентность"})
        assert hits.structuredContent["hits"][0]["id"] == "retry"
        print("search_materials: retry")
        uri = "schedule://current-week"
        assert uri in [str(r.uri) for r in (await client.list_resources()).resources]
        week = json.loads((await client.read_resource(AnyUrl(uri))).contents[0].text)
        assert len(week) == 7
        print(uri, list(week))
        result = await client.call_tool("get_schedule", {"date": "2026-10-12"})
        assert result.structuredContent["lessons"][0]["title"] == "Программирование"
        print(result.structuredContent)
        denied = await client.call_tool(
            "add_reminder", {"text": "Тест", "remind_at": "2099-01-01T10:00:00+03:00"}
        )
        assert denied.isError and denied.content[0].text == "denied"
        print("add_reminder: denied")


if __name__ == "__main__":
    asyncio.run(inspect())
