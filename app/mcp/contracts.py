from datetime import UTC, date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, reset_tzpath

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# Используем закреплённый пакет tzdata на всех платформах.
reset_tzpath(())


class Fault(Exception):
    """Только фиксированные безопасные сообщения."""


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True
    )


City = Annotated[str, StringConstraints(min_length=1, max_length=100)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=500)]


class WeatherIn(Strict):
    city: City


class Day(Strict):
    date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

    @field_validator("date")
    @classmethod
    def calendar(cls, v):
        date.fromisoformat(v)
        return v


class ReminderIn(Strict):
    text: Text
    remind_at: str = Field(
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$"
    )

    @field_validator("remind_at")
    @classmethod
    def timestamp(cls, v):
        datetime.fromisoformat(v)
        return v


def zone(name):
    if not name:
        raise Fault("Сначала задайте часовой пояс командой /timezone Europe/Moscow.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as e:
        raise Fault("Неизвестная зона IANA. Пример — /timezone Europe/Moscow.") from e


def normalize(args, tz, now):
    z = zone(tz)
    dt = datetime.fromisoformat(args.remind_at)
    wall = dt.replace(tzinfo=None)
    variants = set()
    for fold in (0, 1):
        instant = wall.replace(tzinfo=z, fold=fold).astimezone(UTC)
        if instant.astimezone(z).replace(tzinfo=None) == wall:
            variants.add(instant)
    if len(variants) != 1:
        raise Fault("Время неоднозначно или не существует при переводе часов. Уточните время.")
    if dt.astimezone(UTC) not in variants:
        raise Fault("Смещение не совпадает с /timezone. Уточните местное время.")
    if dt <= now:
        raise Fault("Укажите будущее время напоминания.")
    return {"text": args.text, "remind_at": dt.astimezone(z).isoformat()}


class Lesson(Strict):
    start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    title: City
    location: City

    @model_validator(mode="after")
    def order(self):
        if self.end <= self.start:
            raise ValueError
        return self


class Schedule(Day):
    lessons: list[Lesson]


class Place(Strict):
    city: City
    country: City
    region: City


class Observation(Place):
    temperature_c: float = Field(ge=-110, le=70)
    code: int = Field(ge=0, le=99)
    wind: float = Field(ge=0, le=600)
    unit: Literal["km/h"]
    time: str
    timezone: City

    @model_validator(mode="after")
    def valid(self):
        datetime.fromisoformat(self.time)
        if "T" not in self.time:
            raise ValueError
        zone(self.timezone)
        return self


class Weather(Strict):
    observation: Observation | None = None
    options: list[Place] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid(self):
        if self.observation is not None and self.options or len(self.options) == 1:
            raise ValueError
        return self


class Receipt(Strict):
    id: int = Field(gt=0)
    remind_at: str
    timezone: City
    created: bool


INPUT = {"get_weather": WeatherIn, "get_schedule": Day, "add_reminder": ReminderIn}
OUTPUT = {"get_weather": Weather, "get_schedule": Schedule, "add_reminder": Receipt}
DESCRIPTIONS = {
    "get_weather": "Текущая погода. Город в именительном падеже, "
    "при наличии добавь страну и регион через запятую.",
    "get_schedule": "Занятия на конкретный день YYYY-MM-DD.",
    "add_reminder": "Подготовка напоминания. Текст поручения без времени, "
    "remind_at в ISO 8601 со смещением.",
}
WEEK = "schedule://current-week"

CATALOG = "materials://catalog"


class Document(Strict):
    id: Literal["mcp", "context", "schema", "retry"]
    title: City


class Catalog(Strict):
    documents: list[Document] = Field(max_length=10)


class Search(Strict):
    query: str = Field(min_length=1, max_length=512)
    limit: int = Field(default=5, ge=1, le=5)


class Hit(Document):
    excerpt: str = Field(min_length=1, max_length=600)


class Matches(Strict):
    hits: list[Hit] = Field(max_length=5)


class Location(Place):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    def label(self):
        return f"{self.city}, {self.country}, {self.region}"


INPUT["search_materials"] = Search
OUTPUT["search_materials"] = Matches
DESCRIPTIONS["search_materials"] = "Поиск по четырём учебным конспектам с указанием источника."
