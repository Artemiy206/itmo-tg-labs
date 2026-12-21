import json
from datetime import timedelta
from pathlib import Path

import aiohttp

from app.mcp.contracts import Day, Fault, Observation, Place, Schedule, Weather, zone

DEFAULT = Path(__file__).parents[1] / "data/schedule.json"


def timetable(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {day: Schedule(date=day, lessons=items).lessons for day, items in raw.items()}


def schedule(days, day):
    k = Day(date=day).date
    return Schedule(date=k, lessons=days.get(k, [])).model_dump()


def week(days, now, tz):
    today = now.astimezone(zone(tz)).date()
    start = today - timedelta(days=today.weekday())
    keys = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    return {k: schedule(days, k)["lessons"] for k in keys}


GEO = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"


async def get_json(session, url, params):
    for attempt in range(2):
        try:
            async with session.get(
                url, params=params, timeout=aiohttp.ClientTimeout(total=4), allow_redirects=False
            ) as response:
                if response.status >= 500 and not attempt:
                    continue
                if response.status != 200:
                    raise Fault("weather_http")
                return await response.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError) as e:
            if attempt:
                raise Fault(
                    "weather_timeout" if isinstance(e, TimeoutError) else "weather_http"
                ) from e


async def geocode(session, city, fetch=get_json):
    parts = [s.strip().casefold() for s in city.split(",")]
    if not all(parts) or len(parts) > 3:
        raise Fault("weather_city")
    try:
        geo = await fetch(session, GEO, {"name": parts[0], "count": 100, "language": "ru"})
        if (
            not isinstance(geo, dict)
            or not isinstance(geo.get("results", []), list)
            or not ({"generationtime_ms", "results"} & geo.keys())
        ):
            raise ValueError
        candidates = {}
        for row in geo.get("results", []):
            place = Place(
                city=row["name"],
                country=row["country"],
                region=row.get("admin1") or row.get("admin2") or "Регион не указан",
            )
            if place.city.casefold() != parts[0]:
                continue
            if any(s not in (place.country.casefold(), place.region.casefold()) for s in parts[1:]):
                continue
            lat, lon = row["latitude"], row["longitude"]
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
            candidates[(lat, lon)] = place
        return candidates
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as e:
        raise Fault("weather_data") from e


async def weather(session, city, fetch=get_json, *, location=None):
    try:
        if location:
            lat, lon = location.latitude, location.longitude
            place = Place(**location.model_dump(exclude={"latitude", "longitude"}))
        else:
            candidates = await geocode(session, city, fetch)
            if len(candidates) != 1:
                return Weather(options=list(candidates.values())).model_dump()
            (lat, lon), place = next(iter(candidates.items()))
        res = await fetch(
            session,
            FORECAST,
            {
                "latitude": lat,
                "longitude": lon,
                "timezone": "auto",
                "current": "temperature_2m,weather_code,wind_speed_10m",
                "wind_speed_unit": "kmh",
                "temperature_unit": "celsius",
            },
        )
        cur = res["current"]
        units = res["current_units"]
        if units["temperature_2m"] != "°C":
            raise ValueError
        obs = Observation(
            **place.model_dump(),
            temperature_c=cur["temperature_2m"],
            code=cur["weather_code"],
            wind=cur["wind_speed_10m"],
            unit=units["wind_speed_10m"],
            time=cur["time"],
            timezone=res["timezone"],
        )
        return Weather(observation=obs).model_dump()
    except Fault as e:
        if str(e).startswith("weather_"):
            raise
        raise Fault("weather_data") from e
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as e:
        raise Fault("weather_data") from e
