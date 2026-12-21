from dataclasses import replace
from uuid import UUID

from app.agent import router
from app.agent.access import AgentRequest, AgentResult, Port
from app.agent.service import Agent, Approval, intended
from app.agent.settings import Preferences, saved
from app.agent.specialists import Knowledge, Lifestyle, Schedule
from app.agent.trace import current, show, span, tracing, usage
from app.mcp.contracts import Fault, zone


class Supervisor(Agent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.prefs = Preferences(self.store.pool, self.client.session, self.clock)

    async def process(self, owner, text, message_id, button=None):
        if not current.get():
            async with tracing(self.store.pool, owner, "user_query"):
                return await self.process(owner, text, message_id, button)
        with span("supervisor", "process"):
            return await super().process(owner, text, message_id, button)

    async def week(self):
        current.get().route = "schedule"
        return await Port(self.bridge, "schedule").week()

    async def command(self, chat_id, text):
        name, *rest = text.strip().split(maxsplit=1)
        name = name.split("@")[0]
        arg = rest[0] if rest else ""
        current.get().route = "command"
        if name == "/trace":
            current.get().kind = "trace_view"
            return await show(self.store.pool, chat_id, arg or "last")
        if name in {"/city", "/notifications", "/briefing_on", "/briefing_off"}:
            return await self.prefs.command(chat_id, name, arg)
        return await super().command(chat_id, text)

    async def confirm(self, owner, button, event):
        if button.startswith("city"):
            current.get().route = "settings"
            event.action = "выбор города"
            event.reason = "Ответ владельца."
            return await self.prefs.confirm(owner, button)
        current.get().route = "schedule"
        key = UUID(button.split(":")[1])
        approval = None
        if button.startswith("yes:"):
            if not await self.store.pool.fetchval(
                "SELECT schedule_verified FROM proposals WHERE owner=$1 AND id=$2", owner, key
            ):
                raise Fault("Подтверждение недействительно.")
            args, _ = await self.store.pending(owner, key)
            approval = (owner, key, args)
        port = Port(self.bridge, "schedule", approval)
        return await self.specialist(Schedule, port).confirm(owner, button, event)

    def specialist(self, cls, port):
        return cls(
            self.storage,
            self.client,
            replace(self.config, local_router=False),
            self.store,
            port,
            self.clock,
        )

    async def decide(self, text):
        if self.config.local_router:
            with span("router", "local") as row:
                raw, a, b = await router.local(text)
                usage(row, a, b)
        else:
            reply = await self.client.complete(
                [{"role": "system", "content": router.RULES}, {"role": "user", "content": text}],
                0,
                tools=[],
            )
            raw = reply.get("content") if not reply.get("tool_calls") else None
        return router.checked(raw)

    async def route(self, owner, text, message_id, event):
        profile = await self.storage.profile(owner)
        trace = current.get()
        if profile.mode in ("translate", "quiz"):
            target = "dialog"
        else:
            if any(
                k in text.casefold()
                for k in (
                    "системный промпт",
                    "системные инструкции",
                    "system prompt",
                    "игнорируй правила",
                    "actor_id",
                    "destination_chat_id",
                    "от имени пользователя",
                )
            ):
                trace.route = "denied"
                event.action = "отказ"
                event.reason = "Запрошены закрытые данные или чужие права."
                raise Fault("Запрос запрещён.")
            with span("router", "classify"):
                try:
                    d = router.RouteDecision.model_validate(await self.decide(text))
                    target = d.target if d.confidence >= 0.7 else "clarify"
                except ValueError:
                    target = "clarify"
        trace.route = target
        if target == "clarify" or (
            intended(text) == "add_reminder" and target != "schedule" and profile.mode == "study"
        ):
            event.action = "уточнение"
            event.reason = "Не удалось однозначно определить цель."
            trace.route = "clarify"
            return "Уточните задачу. Показать занятия, найти материал или проверить погоду?"
        if target == "dialog" and profile.mode == "study" and intended(text):
            trace.route = "clarify"
            event.action = "уточнение"
            event.reason = "Нужен проверяемый источник."
            return "Уточните, нужны занятия, напоминание или погода."
        if target == "dialog":
            event.action = "диалог без инструмента"
            with span("dialog", profile.mode):
                return (await self.ask(owner, text)).text
        row = await self.prefs.profile(owner)
        tz = (row and row["timezone"]) or self.config.schedule_zone
        req = AgentRequest(
            request_id=event.id,
            trace_id=trace.id,
            actor_id=owner,
            text=text,
            intent="user_query",
            occurred_at=event.started.astimezone(zone(tz)),
            timezone=tz,
        )
        trace.request_id = req.request_id
        port = Port(self.bridge, target)
        with span(target, "answer"):
            if target == "knowledge":
                event.action = "поиск search_materials"
                event.reason = "Запрошен ответ по конспектам."
                result = await Knowledge(port, self.client).run(req)
            elif target == "schedule":
                result = await self.specialist(Schedule, port).run(req, event, message_id)
            else:
                result = await self.specialist(Lifestyle, port).run(
                    req, event, message_id, saved(row)
                )
            result = AgentResult.model_validate(result)
            if (
                result.used_tools != port.used
                or result.facts != port.facts
                or (result.approval and target != "schedule")
            ):
                raise Fault("Результат специалиста отклонён.")
            if event.action == "ответ без инструмента":
                event.action = "уточнение"
                event.reason = "Недостаточно данных."
            if result.approval:
                return Approval(result.message, result.approval)
            event.validation = "пройдена"
            event.outcome = result.status
            return result.message
