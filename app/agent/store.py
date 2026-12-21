from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.mcp.contracts import Fault, zone

MIGRATION = (Path(__file__).parents[1] / "migrations/002_agent.sql").read_text(encoding="utf-8")
MIGRATION += (Path(__file__).parents[1] / "migrations/003_supervisor.sql").read_text(
    encoding="utf-8"
)
GONE = "Подтверждение недействительно, отменено или истекло. Создайте новый запрос."


def payload(row):
    return {
        "text": row["body"],
        "remind_at": row["due"].astimezone(zone(row["timezone"])).isoformat(),
    }


class Store:
    def __init__(self, pool):
        self.pool = pool

    async def timezone(self, owner, name=None):
        if name is None:
            return await self.pool.fetchval(
                "SELECT timezone FROM agent_users WHERE owner=$1", owner
            )
        zone(name)
        async with self.pool.acquire() as db, db.transaction():
            await db.execute(
                """INSERT INTO agent_users(owner,timezone) VALUES($1,$2)
                ON CONFLICT(owner) DO UPDATE SET timezone=excluded.timezone""",
                owner,
                name,
            )
            await db.execute(
                "UPDATE proposals SET state='cancelled' WHERE owner=$1 AND timezone<>$2 "
                "AND state='pending'",
                owner,
                name,
            )
        return name

    async def prepare(self, owner, message, args, tz, *, verified=False):
        async with self.pool.acquire() as db, db.transaction():
            saved = await db.fetchval(
                "SELECT timezone FROM agent_users WHERE owner=$1 FOR UPDATE", owner
            )
            if not saved or saved != tz:
                raise Fault("Сначала проверьте /timezone.")
            existing = await db.fetchrow(
                """SELECT *,expires>clock_timestamp() AND due>clock_timestamp() AS live
            FROM proposals WHERE owner=$1 AND message_id=$2""",
                owner,
                message,
            )
            if existing:
                if (
                    existing["state"] != "pending"
                    or not existing["live"]
                    or payload(existing) != args
                ):
                    raise Fault(GONE)
                return existing["id"]
            await db.execute(
                "UPDATE proposals SET state='cancelled' WHERE owner=$1 AND state='pending'", owner
            )
            key = uuid4()
            await db.execute(
                """INSERT INTO proposals(id,owner,message_id,body,due,timezone,schedule_verified)
                VALUES($1,$2,$3,$4,$5,$6,$7)""",
                key,
                owner,
                message,
                args["text"],
                datetime.fromisoformat(args["remind_at"]),
                tz,
                verified,
            )
            return key

    async def pending(self, owner, key, cancel=False):
        async with self.pool.acquire() as db, db.transaction():
            row = await db.fetchrow(
                """SELECT *,expires>clock_timestamp() AND due>clock_timestamp() AS live
               FROM proposals WHERE owner=$1 AND id=$2 AND state='pending' FOR UPDATE""",
                owner,
                key,
            )
            if row and (cancel or not row["live"]):
                await db.execute(
                    "UPDATE proposals SET state=$3 WHERE owner=$1 AND id=$2",
                    owner,
                    key,
                    "cancelled" if row["live"] else "expired",
                )
        if not row or not row["live"]:
            raise Fault(GONE)
        return payload(row), row["timezone"]

    async def commit(self, owner, key, args):
        async with self.pool.acquire() as db, db.transaction():
            row = await db.fetchrow(
                "SELECT * FROM proposals WHERE owner=$1 AND id=$2 FOR UPDATE", owner, key
            )
            if not row or payload(row) != args or row["state"] not in ("pending", "done"):
                raise Fault(GONE)
            fresh = row["state"] == "pending"
            if fresh:
                item = await db.fetchval(
                    """INSERT INTO reminders(owner,proposal,body,due,timezone)
                SELECT owner,id,body,due,timezone FROM proposals WHERE owner=$1 AND id=$2
                AND expires>clock_timestamp() AND due>clock_timestamp() RETURNING id""",
                    owner,
                    key,
                )
                if item is None:
                    raise Fault(GONE)
                await db.execute(
                    "UPDATE proposals SET state='done' WHERE owner=$1 AND id=$2", owner, key
                )
            else:
                item = await db.fetchval(
                    "SELECT id FROM reminders WHERE owner=$1 AND proposal=$2", owner, key
                )
            return dict(
                id=item, created=fresh, timezone=row["timezone"], remind_at=args["remind_at"]
            )

    async def record(self, owner, event, duration):
        await self.pool.execute(
            """INSERT INTO agent_audit
         (owner,request_id,started,action,summary,validation,outcome,reason,duration_ms)
         VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
            owner,
            event.id,
            event.started,
            event.action,
            event.summary,
            event.validation,
            event.outcome,
            event.reason,
            duration,
        )

    async def latest(self, owner):
        return await self.pool.fetchrow(
            "SELECT * FROM agent_audit WHERE owner=$1 ORDER BY id DESC LIMIT 1", owner
        )
