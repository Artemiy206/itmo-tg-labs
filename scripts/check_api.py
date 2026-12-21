"""Проверка бесплатной модели без Telegram, Docker и вывода содержимого ответа."""

import asyncio
from time import monotonic

import aiohttp

from app.llm import ModelError, decode_reply, http_detail
from scripts.tokenrouter import MODEL, ROOT, URL, read


def classify(status, body):
    if status == 200 and isinstance(body, dict) and "choices" in body:
        try:
            decode_reply(body)
            return "HTTP 200. Получен текст модели.", True
        except ModelError as error:
            return f"HTTP 200. {error}", False
    # Не сохраняем произвольные поля сервиса, включая текст ошибки.
    error = body.get("error", body) if isinstance(body, dict) else body
    text = str(error).lower()
    for markers, reason in [
        (("insufficient", "balance", "credit", "欠费", "余额"), "Ограничение баланса или квоты"),
        (("invalid api key", "invalid token", "invalid_api_key"), "Ключ отклонён"),
        (("concurrency", "concurrent"), "Лимит одновременных запросов"),
        (("rate limit", "rate_limit", "too many requests"), "Лимит частоты запросов"),
        (
            ("no available channel", "no available provider", "overload", "capacity", "无可用渠道"),
            "Нет свободного маршрута модели",
        ),
        (("temperature", "max_tokens", "unsupported parameter"), "Параметры запроса отклонены"),
        (("model_not_found", "model not found"), "Модель не найдена"),
        (("cloudflare", "captcha"), "Защита на стороне сайта"),
    ]:
        if any(m in text for m in markers):
            return f"HTTP {status}. {reason}.", False
    return (http_detail(status) if status != 200 else "HTTP 200. Нет ожидаемого ответа API."), False


async def probe(session, key, payload):
    try:
        async with session.post(
            URL + "/chat/completions",
            headers={"Authorization": "Bearer " + key},
            json=payload,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=50),
        ) as response:
            try:
                body = await response.json(content_type=None)
            except ValueError:
                body = (await response.read())[:2048].decode(errors="ignore")
            return classify(response.status, body)
    except aiohttp.ClientConnectorDNSError:
        return "DNS не смог определить адрес API.", False
    except aiohttp.ClientSSLError:
        return "Ошибка TLS при проверке соединения.", False
    except TimeoutError:
        return "Тайм-аут 50 секунд.", False
    except (aiohttp.ClientError, OSError):
        return "Не удалось выполнить сетевой запрос.", False


async def check(report):
    data = read(ROOT / ".env")
    if (data.get("LLM_BASE_URL"), data.get("LLM_MODEL")) != (URL, MODEL) or not data.get(
        "LLM_API_KEY"
    ):
        report("Проверьте настройки TokenRouter. Запрос не отправлен.")
        return False
    base = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "Answer very briefly."},
            {"role": "user", "content": "Reply with OK."},
        ],
    }
    async with aiohttp.ClientSession() as session:
        for label, payload in [
            (
                "Запрос бота",
                dict(base, temperature=0.3, max_tokens=int(data.get("MAX_TOKENS", 1024))),
            ),
            ("Без дополнительных параметров", base),
        ]:
            start = monotonic()
            result, ok = await probe(session, data["LLM_API_KEY"], payload)
            report(f"{label} за {monotonic() - start:.1f} с. {result}")
            if ok or not result.startswith(("HTTP 400.", "HTTP 422.")):
                return ok
    return False


if __name__ == "__main__":
    (ROOT / "runs").mkdir(exist_ok=True)
    with (ROOT / "runs" / "api-check.log").open("w", encoding="utf-8") as log:

        def report(message):
            print(message, flush=True)
            print(message, file=log, flush=True)

        report("Проверяю " + MODEL)
        try:
            raise SystemExit(0 if asyncio.run(check(report)) else 1)
        except Exception:
            report("Проверка прервана. Проверьте локальную конфигурацию.")
            raise SystemExit(1) from None
