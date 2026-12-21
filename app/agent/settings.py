from datetime import timedelta
from uuid import UUID, uuid4

from app.agent.service import Approval
from app.agent.trace import span
from app.mcp.contracts import Fault, Location, WeatherIn
from app.mcp.services import geocode


def saved(row):
    return Location.model_validate_json(row["location"]) if row and row["location"] else None


class Preferences:
    def __init__(self, pool, session, clock):
        self.pool, self.session, self.clock = pool, session, clock

    async def bind(self, owner, destination):
        if owner <= 0 or destination != owner:
            raise Fault("Требуется личный чат.")
        await self.pool.execute(
            """INSERT INTO agent_users(owner,destination_chat_id) VALUES($1,$2)
            ON CONFLICT(owner) DO UPDATE SET destination_chat_id=excluded.destination_chat_id""",
            owner,
            destination,
        )

    async def profile(self, owner):
        return await self.pool.fetchrow("SELECT * FROM agent_users WHERE owner=$1", owner)

    async def lookup(self, text):
        if "," not in text:
            raise Fault("Укажите /city город, страна.")
        with span("settings", "geocode"):
            try:
                options = await geocode(self.session, WeatherIn(city=text).city)
            except Fault as e:
                raise Fault("Геокодирование недоступно. Проверьте город и страну.") from e
        if not options:
            raise Fault("Город не найден.")
        if len(options) > 1:
            raise Fault(
                "Повторите /city с регионом.\n"
                + "\n".join(
                    f"{p.city}, {p.country}, {p.region}" for p in list(options.values())[:5]
                )
            )
        (lat, lon), p = next(iter(options.items()))
        return Location(**p.model_dump(), latitude=lat, longitude=lon)

    async def command(self, owner, name, arg):
        if name == "/city":
            place = await self.lookup(arg)
            key = uuid4()
            await self.pool.execute(
                """UPDATE agent_users SET city_label=$2,city_key=$3,
                city_expires=$4 WHERE owner=$1""",
                owner,
                place.label(),
                key,
                self.clock() + timedelta(minutes=5),
            )
            return Approval("Подтвердить город в течение 5 минут?\n" + place.label(), key, "city")
        if name == "/briefing_on":
            if not await self.pool.fetchval(
                """UPDATE agent_users SET briefing=true WHERE owner=$1
                AND location IS NOT NULL
                AND timezone IS NOT NULL
                AND destination_chat_id IS NOT NULL
                RETURNING true""",
                owner,
            ):
                raise Fault("Сначала задайте /timezone и подтвердите /city.")
            return "Сводка включена на 08:00 местного времени."
        if name == "/briefing_off":
            await self.pool.execute("UPDATE agent_users SET briefing=false WHERE owner=$1", owner)
            return "Сводка отключена."
        row = await self.profile(owner)
        place = saved(row)
        return (
            f"Город — {place.label() if place else 'не задан'}\n"
            f"Зона — {row['timezone'] or 'не задана'}\n"
            f"Сводка — {'включена, 08:00' if row['briefing'] else 'отключена'}"
        )

    async def confirm(self, owner, button):
        op, key = button.split(":", 1)
        key = UUID(key)
        row = await self.profile(owner)
        if (
            op not in ("cityyes", "cityno")
            or not row
            or row["city_key"] != key
            or row["city_expires"] <= self.clock()
        ):
            raise Fault("Выбор города недействителен.")
        place = await self.lookup(row["city_label"]) if op == "cityyes" else None
        if place and place.label() != row["city_label"]:
            raise Fault("Город изменился, повторите /city.")
        if not await self.pool.fetchval(
            """UPDATE agent_users SET location=coalesce($3::jsonb,location),
            city_key=NULL,city_label=NULL,city_expires=NULL WHERE owner=$1 AND city_key=$2
            AND city_expires>$4 RETURNING true""",
            owner,
            key,
            place.model_dump_json() if place else None,
            self.clock(),
        ):
            raise Fault("Выбор города недействителен.")
        return "Город сохранён. " + place.label() if place else "Выбор города отменён."
