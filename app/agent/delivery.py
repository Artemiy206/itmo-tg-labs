"""Очередь PostgreSQL. Время подменяется в тестах, сетевые вызовы ограничены."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter, TelegramServerError

from app.agent.access import AgentRequest, AgentResult, Port
from app.agent.settings import saved
from app.agent.specialists import Knowledge, Lifestyle, Schedule
from app.agent.trace import span, tracing
from app.mcp.contracts import zone

log = logging.getLogger(__name__)
REM = "reminder_delivery"
DAY = "daily_briefing"


def expired(kind, due, now):
    return now > due + timedelta(minutes=15 if kind == REM else 60)


class Delivery:
    def __init__(self, pool, bridge, send, clock=lambda: datetime.now(UTC)):
        self.pool, self.bridge, self.send, self.clock = pool, bridge, send, clock

    async def prepare(self):
        now = self.clock()
        await self.pool.execute(
            """INSERT INTO outbox(id,owner,kind,reminder,due,next_try)
            SELECT gen_random_uuid(),r.owner,'reminder_delivery',r.id,r.due,r.due
            FROM reminders r JOIN agent_users u ON u.owner=r.owner
            WHERE u.destination_chat_id IS NOT NULL AND r.due<=$1
            AND NOT EXISTS(SELECT 1 FROM outbox o WHERE o.reminder=r.id)
            ON CONFLICT DO NOTHING""",
            now,
        )
        users = await self.pool.fetch("""SELECT owner,timezone FROM agent_users WHERE briefing
            AND destination_chat_id IS NOT NULL AND location IS NOT NULL
            AND timezone IS NOT NULL""")
        for u in users:
            local = now.astimezone(zone(u["timezone"]))
            due = local.replace(hour=8, minute=0, second=0, microsecond=0)
            if local >= due:
                await self.pool.execute(
                    """INSERT INTO outbox(id,owner,kind,local_day,due,next_try)
                    VALUES($1,$2,'daily_briefing',$3,$4,$4) ON CONFLICT DO NOTHING""",
                    uuid4(),
                    u["owner"],
                    local.date(),
                    due,
                )

    async def claim(self):
        now = self.clock()
        return await self.pool.fetchrow(
            """UPDATE outbox SET state='sending',lease=gen_random_uuid(),
            next_try=$1::timestamptz+interval '90 seconds' WHERE id=(
                SELECT id FROM outbox WHERE state IN ('pending','retry','sending')
                AND next_try<=$1 AND due<=$1 ORDER BY due,id FOR UPDATE SKIP LOCKED LIMIT 1
            ) RETURNING *""",
            now,
        )

    async def finish(self, job, state, code=None, delay=0):
        now = self.clock()
        await self.pool.execute(
            """UPDATE outbox SET state=$3,error_code=$4,next_try=$5,
            sent_at=$6,lease=NULL WHERE id=$1 AND lease=$2""",
            job["id"],
            job["lease"],
            state,
            code,
            now + timedelta(seconds=delay),
            now if state == "sent" else None,
        )

    async def reminders(self, req):
        start = req.occurred_at.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = await self.pool.fetch(
            """SELECT due,body FROM reminders WHERE owner=$1
            AND due>=$2 AND due<$3 ORDER BY due""",
            req.actor_id,
            start,
            start + timedelta(days=1),
        )
        return (
            "\n".join(f"{r['due'].astimezone(start.tzinfo):%H:%M} {r['body']}" for r in rows)
            or "Нет напоминаний."
        )

    async def briefing(self, user, trace):
        now = self.clock().astimezone(zone(user["timezone"]))
        req = AgentRequest(
            actor_id=user["owner"],
            occurred_at=now,
            timezone=user["timezone"],
            text="",
            intent=DAY,
            request_id=trace.request_id,
            trace_id=trace.id,
        )

        async def section(role, title, fn):
            try:
                with span(role, "briefing"):
                    async with asyncio.timeout(10):
                        value = await fn()
                        if role != "database":
                            value = AgentResult.model_validate(value).message
                        return title + "\n" + value[:800] + ("…" if len(value) > 800 else "")
            except TimeoutError:
                return title + "\nПревышено время ожидания."
            except Exception:
                return title + "\nИсточник недоступен."

        parts = await asyncio.gather(
            section(
                "schedule", "Занятия", lambda: Schedule.day(Port(self.bridge, "schedule"), req)
            ),
            section("database", "Напоминания", lambda: self.reminders(req)),
            section(
                "lifestyle",
                "Погода",
                lambda: Lifestyle.saved(Port(self.bridge, "lifestyle"), saved(user)),
            ),
            section(
                "knowledge",
                "Учебный фокус",
                lambda: Knowledge(Port(self.bridge, "knowledge")).run(req),
            ),
        )
        return f"Сводка · {now:%d.%m.%Y %H:%M} ({req.timezone})\n\n" + "\n\n".join(parts)

    async def deliver(self, job, trace):
        now = self.clock()
        kind, owner = job["kind"], job["owner"]
        if expired(kind, job["due"], now):
            return await self.finish(job, "missed", "late")
        if job["attempts"] >= 3:
            return await self.finish(job, "failed", "attempt_limit")
        user = await self.pool.fetchrow("SELECT * FROM agent_users WHERE owner=$1", owner)
        if kind == REM:
            body = await self.pool.fetchval(
                "SELECT body FROM reminders WHERE id=$1 AND owner=$2", job["reminder"], owner
            )
            text = "Напоминание · " + body
        else:
            if not user["briefing"] or not saved(user) or not user["timezone"]:
                return await self.finish(job, "cancelled", "consent")
            text = await self.briefing(user, trace)
        # Повторно читаем согласие и назначение после ожидания всех источников.
        latest = await self.pool.fetchrow("SELECT * FROM agent_users WHERE owner=$1", owner)
        now = self.clock()
        if expired(kind, job["due"], now):
            return await self.finish(job, "missed", "late")
        if latest["destination_chat_id"] != owner or (
            kind == DAY
            and (
                not latest["briefing"]
                or latest["location"] != user["location"]
                or latest["timezone"] != user["timezone"]
                or now.astimezone(zone(latest["timezone"])).replace(
                    hour=8, minute=0, second=0, microsecond=0
                )
                != job["due"]
            )
        ):
            return await self.finish(job, "cancelled", "settings")
        if kind == REM and now > job["due"]:
            text = "Доставлено с задержкой.\n" + text
        attempt = await self.pool.fetchval(
            """UPDATE outbox SET attempts=attempts+1
            WHERE id=$1 AND lease=$2 AND attempts<3 RETURNING attempts""",
            job["id"],
            job["lease"],
        )
        if not attempt:
            return
        try:
            with span("telegram", "send"):
                async with asyncio.timeout(15):
                    await self.send(latest["destination_chat_id"], text, parse_mode=None)
        except (OSError, TelegramNetworkError, TelegramRetryAfter, TelegramServerError) as e:
            delay = max(30 * attempt, getattr(e, "retry_after", 0))
            return await self.finish(
                job, "retry" if attempt < 3 else "failed", type(e).__name__, delay
            )
        except Exception as e:
            return await self.finish(job, "failed", type(e).__name__)
        await self.finish(job, "sent")

    async def tick(self):
        await self.prepare()
        for _ in range(50):
            job = await self.claim()
            if not job:
                break
            async with tracing(self.pool, job["owner"], job["kind"]) as trace:
                with span("worker", "delivery") as row:
                    await self.deliver(job, trace)
                    state = await self.pool.fetchrow(
                        "SELECT state,error_code FROM outbox WHERE id=$1", job["id"]
                    )
                    row[3], row[5] = state["state"], state["error_code"]

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception as exc:
                log.warning("delivery failure=%s", type(exc).__name__)
            await asyncio.sleep(10)
