"""В одной строке хранится только завершённая пара реплик."""

from dataclasses import dataclass

import asyncpg

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    chat_id BIGINT PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT 'study' CHECK (mode IN ('study', 'translate', 'quiz')),
    temperature DOUBLE PRECISION NOT NULL DEFAULT 0.3 CHECK (temperature IN (0, 0.3, 0.7, 1))
);
CREATE TABLE IF NOT EXISTS turns (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chat_id BIGINT NOT NULL REFERENCES profiles(chat_id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS turns_recent ON turns (chat_id, id DESC);
"""


@dataclass(frozen=True)
class Profile:
    mode: str = "study"
    temperature: float = 0.3


class Storage:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def initialize(self):
        await self.pool.execute(SCHEMA)

    async def profile(self, chat_id):
        row = await self.pool.fetchrow(
            "SELECT mode, temperature FROM profiles WHERE chat_id = $1", chat_id
        )
        if row is None:
            await self.pool.execute(
                "INSERT INTO profiles(chat_id) VALUES ($1) ON CONFLICT DO NOTHING", chat_id
            )
            return Profile()
        return Profile(**row)

    async def switch(self, chat_id, mode):
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """INSERT INTO profiles(chat_id, mode) VALUES ($1, $2)
                   ON CONFLICT (chat_id) DO UPDATE SET mode = EXCLUDED.mode""",
                chat_id,
                mode,
            )
            await conn.execute("DELETE FROM turns WHERE chat_id = $1", chat_id)

    async def set_temperature(self, chat_id, value):
        await self.pool.execute(
            """INSERT INTO profiles(chat_id, temperature) VALUES ($1, $2)
               ON CONFLICT (chat_id) DO UPDATE SET temperature = EXCLUDED.temperature""",
            chat_id,
            value,
        )

    async def reset(self, chat_id):
        await self.pool.execute("DELETE FROM turns WHERE chat_id = $1", chat_id)

    async def history(self, chat_id, limit):
        rows = await self.pool.fetch(
            """SELECT question, answer FROM turns
               WHERE chat_id = $1 ORDER BY id DESC LIMIT $2""",
            chat_id,
            limit,
        )
        return [(row["question"], row["answer"]) for row in reversed(rows)]

    async def save(self, chat_id, question, answer):
        await self.pool.execute(
            "INSERT INTO turns(chat_id, question, answer) VALUES ($1, $2, $3)",
            chat_id,
            question,
            answer,
        )
