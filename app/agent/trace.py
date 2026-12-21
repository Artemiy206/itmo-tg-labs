from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID, uuid4

current = ContextVar("current", default=None)


class Trace:
    def __init__(self, owner, kind):
        self.id, self.request_id = uuid4(), uuid4()
        self.owner, self.kind = owner, kind
        self.route = kind
        self.started = datetime.now(UTC)
        self.rows = []

    async def save(self, pool):
        async with pool.acquire() as db, db.transaction():
            await db.execute(
                "INSERT INTO traces VALUES($1,$2,$3,$4,$5,$6)",
                self.id,
                self.request_id,
                self.owner,
                self.started,
                self.kind,
                self.route,
            )
            await db.executemany(
                "INSERT INTO spans VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                [(self.id, i, *r) for i, r in enumerate(self.rows, 1)],
            )


@asynccontextmanager
async def tracing(pool, owner, kind):
    trace = Trace(owner, kind)
    token = current.set(trace)
    try:
        yield trace
    finally:
        current.reset(token)
        await trace.save(pool)


@contextmanager
def span(component, operation, tool=None):
    trace = current.get()
    row = [component, operation, 0, "ok", tool, None, None, None]
    if trace:
        trace.rows.append(row)
    start = monotonic()
    try:
        yield row
    except BaseException as e:
        row[3], row[5] = "error", type(e).__name__
        raise
    finally:
        row[2] = round((monotonic() - start) * 1000)


def usage(row, a, b):
    row[6:] = [v if type(v) is int and 0 <= v < 2**31 else None for v in (a, b)]


async def show(pool, owner, key):
    try:
        wanted = None if key == "last" else UUID(key)
    except ValueError:
        return "Используйте /trace last или /trace UUID."
    t = await pool.fetchrow(
        """SELECT * FROM traces WHERE owner=$1 AND ($2::uuid IS NULL OR id=$2)
        AND kind<>'trace_view' ORDER BY started DESC LIMIT 1""",
        owner,
        wanted,
    )
    if not t:
        return "Трасса не найдена."
    rows = await pool.fetch("SELECT * FROM spans WHERE trace_id=$1 ORDER BY seq", t["id"])
    return "\n".join(
        [f"{t['id']} · {t['route']}"]
        + [
            f"{r['seq']}. {r['component']} / {r['operation']} {r['tool'] or ''} "
            f"{r['duration_ms']} мс · {r['status']} {r['error_code'] or ''}"
            for r in rows
        ]
    )
