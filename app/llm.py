"""Клиент OpenAI-совместимого Chat Completions API."""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from math import ceil
from time import monotonic
from uuid import uuid4

import aiohttp

from app.agent.trace import span, usage
from app.config import Settings

logger = logging.getLogger(__name__)


class ModelError(Exception):
    """В чат отправляется только сообщение, диагностика остаётся локальной."""

    def __init__(self, message, *, detail="", retry_after=None):
        self.retry_after = retry_after
        super().__init__(message)
        self.detail = detail


def http_detail(code):
    hint = {
        400: "API отклонил параметры запроса.",
        401: "Проверьте ключ API.",
        402: "Проверьте доступ к бесплатному тарифу.",
        403: "Доступ запрещён. Проверьте права ключа.",
        404: "Проверьте адрес API и доступность модели.",
        422: "API не принял формат запроса.",
        429: "Превышен лимит запросов. Повторите позже.",
    }.get(code, "Ошибка сервиса модели." if code >= 500 else "Запрос отклонён.")
    return f"HTTP {code}. {hint}"


@dataclass(frozen=True)
class Reply:
    text: str
    usage: dict = field(default_factory=dict)


def decode_reply(data):
    try:
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ModelError("Ответ оборвался из-за лимита. Попросите ответить короче.")
        if choice.get("finish_reason") not in (None, "stop"):
            raise ModelError("Модель не завершила ответ. Переформулируйте вопрос.")
        text = choice["message"]["content"]
        if not isinstance(text, str) or not text.strip() or "\x00" in text:
            raise ValueError
        text.encode("utf-8")
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise ModelError("Модель не вернула текст. Попробуйте ещё раз.") from None
    usage = data.get("usage")
    return Reply(text, usage if isinstance(usage, dict) else {})


async def rate_error(response, groq):
    # Не выводим текст ответа, идентификаторы организации и заголовки целиком.
    header = response.headers.get("Retry-After")
    delay = None
    if isinstance(header, str) and re.fullmatch(r"[0-9]{1,9}(?:[.][0-9]{1,9})?", header):
        delay = max(1, ceil(float(header)))
    info = ["HTTP 429."]
    try:
        body = await response.json(content_type=None)
    except (ValueError, aiohttp.ClientError, RecursionError):
        body = {}
    error = body.get("error", {}) if isinstance(body, dict) else {}
    message = str(error).lower()
    for markers, explanation in [
        (("request too large", "reduce your message"), "Запрос слишком большой для квоты."),
        (("tokens per minute", "(tpm)"), "Лимит токенов в минуту."),
        (("tokens per day", "(tpd)"), "Лимит токенов в сутки."),
        (("requests per minute", "(rpm)"), "Лимит запросов в минуту."),
        (("requests per day", "(rpd)"), "Лимит запросов в сутки."),
        (("quota", "billing", "credit"), "Ограничение квоты аккаунта."),
        (("cloudflare", "captcha"), "Ограничение на стороне сетевого шлюза."),
    ]:
        if any(item in message for item in markers):
            info.append(explanation)
            break
    else:
        info.append("Тип ограничения не указан.")
    if groq:
        for name, title in [
            ("requests", "Осталось запросов за сутки"),
            ("tokens", "Осталось токенов за минуту"),
        ]:
            value = response.headers.get("x-ratelimit-remaining-" + name)
            if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
                info.append(f"{title} — {int(value)}.")
    wait = f"Повторите через {delay} с." if delay else "Попробуйте позже."
    info.append(wait if delay else "Срок ожидания не указан.")
    return ModelError(
        "Сервис модели ограничил запросы. " + wait, detail=" ".join(info), retry_after=delay
    )


class Client:
    def __init__(self, session: aiohttp.ClientSession, config: Settings):
        self.session = session
        self.config = config

    async def complete(self, messages, temperature, *, tools=None):
        try:
            async with asyncio.timeout(self.config.llm_timeout):
                start = monotonic()
                try:
                    return await self._request(messages, temperature, tools)
                except ModelError as error:
                    delay = error.retry_after
                    if (
                        not delay
                        or delay > 20
                        or monotonic() - start + delay + 2 >= self.config.llm_timeout
                    ):
                        raise
                    logger.warning("HTTP 429. Повтор через %s с.", delay)
                    await asyncio.sleep(delay)
                return await self._request(messages, temperature, tools)
        except TimeoutError:
            raise ModelError("Модель не успела ответить. Попробуйте ещё раз.") from None

    async def _request(self, messages, temperature, tools=None):
        with span("llm", "completion") as step:
            return await self._exchange(messages, temperature, tools, step)

    async def _exchange(self, messages, temperature, tools, step):
        cfg = self.config
        request_id = uuid4().hex
        started = monotonic()
        logger.info("llm start request=%s model=%s", request_id, cfg.llm_model)
        status = "error"
        options = {}
        if tools:
            options.update(tools=tools, tool_choice="auto")
        if (
            cfg.llm_base_url == "https://api.groq.com/openai/v1"
            and cfg.llm_model == "qwen/qwen3.8-27b"
        ):
            options["reasoning_effort"] = "none"
        try:
            async with self.session.post(
                cfg.llm_base_url + "/chat/completions",
                headers={"Authorization": f"Bearer {cfg.llm_api_key}"},
                json={
                    "model": cfg.llm_model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": cfg.max_tokens,
                    **options,
                },
                timeout=aiohttp.ClientTimeout(total=cfg.llm_timeout),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    status = f"http_{response.status}"
                    if response.status == 429:
                        raise await rate_error(
                            response, cfg.llm_base_url == "https://api.groq.com/openai/v1"
                        )
                    raise ModelError(
                        "Сервис модели недоступен. Попробуйте позже.",
                        detail=http_detail(response.status),
                    )
                data = await response.json(content_type=None)
            meta = data.get("usage") if isinstance(data, dict) else None
            if isinstance(meta, dict):
                usage(step, meta.get("prompt_tokens"), meta.get("completion_tokens"))
            if tools is not None:
                try:
                    choice = data["choices"][0]
                    msg = choice["message"]
                    if not isinstance(msg, dict):
                        raise ValueError
                    if not msg.get("tool_calls"):
                        decode_reply(data)
                    elif choice.get("finish_reason") not in ("stop", "tool_calls"):
                        raise ValueError
                except (KeyError, TypeError, IndexError, ValueError) as e:
                    raise ModelError("Модель вернула некорректное решение.") from e
                status = "ok"
                return msg
            result = decode_reply(data)
            status = "ok"
            return result
        except TimeoutError:
            status = "timeout"
            raise ModelError("Модель не успела ответить. Попробуйте ещё раз.") from None
        except (aiohttp.ClientError, OSError, ValueError, RecursionError) as exc:
            detail = "Ошибка соединения с API."
            if isinstance(exc, aiohttp.ClientConnectorDNSError):
                detail = "Не удалось определить IP-адрес API (DNS)."
            elif isinstance(exc, aiohttp.ClientSSLError):
                detail = "Ошибка защищённого соединения (TLS)."
            elif isinstance(exc, (ValueError, RecursionError)):
                detail = "Некорректный формат ответа API."
            raise ModelError("Сервис модели недоступен. Попробуйте позже.", detail=detail) from None
        finally:
            logger.info(
                "llm %s request=%s model=%s elapsed_ms=%.0f",
                status,
                request_id,
                cfg.llm_model,
                (monotonic() - started) * 1000,
            )
