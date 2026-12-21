from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator

from app.agent.trace import span
from app.mcp.contracts import (
    CATALOG,
    INPUT,
    OUTPUT,
    WEEK,
    Fault,
    Matches,
    Receipt,
    Schedule,
    Strict,
    Weather,
    zone,
)

TOOLS = {
    "schedule": {"get_schedule", "add_reminder"},
    "knowledge": {"search_materials"},
    "lifestyle": {"get_weather"},
}
RESOURCES = {"schedule": WEEK, "knowledge": CATALOG}


class AgentRequest(Strict):
    request_id: UUID
    trace_id: UUID
    actor_id: int = Field(gt=0)
    text: str
    intent: Literal["user_query", "daily_briefing"]
    occurred_at: AwareDatetime
    timezone: str

    @field_validator("timezone")
    @classmethod
    def validate_zone(cls, value):
        zone(value)
        return value


class AgentResult(Strict):
    status: Literal["success", "needs_clarification", "not_found", "failed"]
    message: str = Field(min_length=1)
    facts: list[Schedule | Weather | Matches | Receipt]
    used_tools: list[Literal["get_weather", "get_schedule", "search_materials", "add_reminder"]]
    error_code: str | None = None
    approval: UUID | None = None


class Port:
    def __init__(self, bridge, role, confirmed=None):
        self._bridge, self.role, self.confirmed = bridge, role, confirmed
        self.used = []
        self.facts = []

    @property
    def tools(self):
        return {k: v for k, v in self._bridge.tools.items() if k in TOOLS.get(self.role, set())}

    async def call(self, name, args, *, owner=None, key=None, location=None):
        if name not in self.tools or len(self.used) >= 2:
            raise Fault("Вызов инструмента запрещён.")
        if name == "add_reminder" and (
            not owner or not key or self.confirmed != (owner, key, args)
        ):
            raise Fault("Требуется подтверждение.")
        clean = INPUT[name].model_validate(args).model_dump()
        with span(self.role, "call", name):
            self.used.append(name)
            data = await self._bridge.call(name, clean, owner=owner, key=key, location=location)
            fact = OUTPUT[name].model_validate(data)
            self.facts.append(fact)
            return fact.model_dump()

    async def read(self, uri):
        if uri != RESOURCES.get(self.role) or uri not in self._bridge.resources:
            raise Fault("Ресурс недоступен.")
        with span(self.role, "read", uri):
            if uri == CATALOG:
                return await self._bridge.catalog()
            days = await self._bridge.week()
            self.facts.extend(Schedule.model_validate(d) for d in days)
            return days

    async def week(self):
        return await self.read(WEEK)

    def result(self, message, status="success", key=None):
        return AgentResult(
            message=message, status=status, facts=self.facts, used_tools=self.used, approval=key
        )
