"""Клиент OpenAI-совместимого Chat Completions API."""

import logging
from dataclasses import dataclass, field
from time import monotonic
from uuid import uuid4

import aiohttp

from app.config import Settings

logger = logging.getLogger(__name__)


class ModelError(Exception):
    """Только безопасные, заранее заданные сообщения."""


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


class Client:
    def __init__(self, session: aiohttp.ClientSession, config: Settings):
        self.session = session
        self.config = config

    async def complete(self, messages, temperature):
        cfg = self.config
        request_id = uuid4().hex
        started = monotonic()
        logger.info("llm start request=%s model=%s", request_id, cfg.llm_model)
        status = "error"
        try:
            async with self.session.post(
                cfg.llm_base_url + "/chat/completions",
                headers={"Authorization": f"Bearer {cfg.llm_api_key}"},
                json={
                    "model": cfg.llm_model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": cfg.max_tokens,
                },
                timeout=aiohttp.ClientTimeout(total=cfg.llm_timeout),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    status = f"http_{response.status}"
                    raise ModelError("Сервис модели недоступен. Попробуйте позже.")
                data = await response.json(content_type=None)
            result = decode_reply(data)
            status = "ok"
            return result
        except TimeoutError:
            status = "timeout"
            raise ModelError("Модель не успела ответить. Попробуйте ещё раз.") from None
        except (aiohttp.ClientError, OSError, ValueError, RecursionError):
            raise ModelError("Сервис модели недоступен. Попробуйте позже.") from None
        finally:
            logger.info(
                "llm %s request=%s model=%s elapsed_ms=%.0f",
                status,
                request_id,
                cfg.llm_model,
                (monotonic() - started) * 1000,
            )
