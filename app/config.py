"""Единственное место чтения и проверки настроек приложения."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from aiogram.utils.token import TokenValidationError, validate_token
from dotenv import dotenv_values


class ConfigError(ValueError):
    """Ошибка настройки без секретных значений в сообщении."""


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    postgres_password: str = field(repr=False)
    telegram_proxy_url: str = field(default="", repr=False)
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_db: str = "bot"
    postgres_user: str = "bot"
    log_level: str = "INFO"
    health_port: int = 8080
    local_router: bool = False
    schedule_path: str = ""
    schedule_zone: str = "Europe/Moscow"

    llm_base_url: str = field(default="", repr=False)
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""
    history_messages: int = 12
    context_chars: int = 12000
    max_tokens: int = 1024
    llm_timeout: int = 120

    @classmethod
    def load(
        cls, env_file: Path | str = ".env", *, environ: Mapping[str, str] | None = None
    ) -> "Settings":
        values = {
            **dotenv_values(env_file, interpolate=False),
            **(os.environ if environ is None else environ),
        }

        def value(key: str, default: str = "") -> str:
            return values.get(key) or default

        def port(key: str, default: str) -> int:
            try:
                result = int(value(key, default))
                if not 1 <= result <= 65535:
                    raise ValueError
                return result
            except ValueError:
                raise ConfigError(f"{key}: нужен номер порта от 1 до 65535.") from None

        token = value("BOT_TOKEN")
        try:
            validate_token(token)
        except TokenValidationError:
            raise ConfigError("BOT_TOKEN: укажите токен, полученный у BotFather.") from None
        password = value("POSTGRES_PASSWORD")
        if not password:
            raise ConfigError("POSTGRES_PASSWORD: пароль базы данных не задан.")
        proxy = value("TELEGRAM_PROXY_URL")
        if proxy:
            try:
                parsed = urlsplit(proxy)
                if (
                    parsed.scheme not in {"http", "socks5"}
                    or not parsed.hostname
                    or not parsed.port
                    or parsed.path not in {"", "/"}
                    or parsed.query
                    or parsed.fragment
                ):
                    raise ValueError
            except ValueError:
                raise ConfigError(
                    "TELEGRAM_PROXY_URL: нужен http://host:port или socks5://host:port; "
                    "при необходимости добавьте user:password@."
                ) from None
        level = value("LOG_LEVEL", "INFO").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("LOG_LEVEL: используйте DEBUG, INFO, WARNING, ERROR или CRITICAL.")

        def required(key):
            result = value(key).strip()
            if not result or "\n" in result or "\r" in result:
                raise ConfigError(f"{key}: задайте непустое значение в одну строку.")
            return result

        def number(key, default, minimum, maximum):
            try:
                result = int(value(key, str(default)))
                if minimum <= result <= maximum:
                    return result
            except ValueError:
                pass
            raise ConfigError(f"{key}: нужно целое число от {minimum} до {maximum}.")

        url = required("LLM_BASE_URL").rstrip("/")
        try:
            api = urlsplit(url)
            local = api.hostname in {"localhost", "127.0.0.1", "::1"}
            if (
                not api.hostname
                or api.username is not None
                or api.query
                or api.fragment
                or api.port == 0
                or any(c.isspace() for c in url)
                or (api.scheme != "https" and not (local and api.scheme == "http"))
            ):
                raise ValueError
        except ValueError:
            raise ConfigError("LLM_BASE_URL: укажите HTTPS API или локальный HTTP API.") from None
        model = required("LLM_MODEL")
        if len(model) > 160 or any(c.isspace() for c in model):
            raise ConfigError("LLM_MODEL: укажите идентификатор модели без пробелов.")
        return cls(
            local_router=value("LAB2_LOCAL_ROUTER") == "1",
            schedule_path=value("SCHEDULE_PATH", ""),
            schedule_zone=value("SCHEDULE_ZONE", "Europe/Moscow"),
            llm_base_url=url,
            llm_api_key=required("LLM_API_KEY"),
            llm_model=model,
            history_messages=number("HISTORY_MESSAGES", 12, 2, 200),
            context_chars=number("CONTEXT_CHARS", 12000, 512, 1000000),
            max_tokens=number("MAX_TOKENS", 1024, 1, 32768),
            llm_timeout=number("LLM_TIMEOUT", 120, 1, 600),
            bot_token=token,
            postgres_password=password,
            telegram_proxy_url=proxy,
            postgres_host=value("POSTGRES_HOST", "127.0.0.1"),
            postgres_port=port("POSTGRES_PORT", "5432"),
            postgres_db=value("POSTGRES_DB", "bot"),
            postgres_user=value("POSTGRES_USER", "bot"),
            log_level=level,
            health_port=port("HEALTH_PORT", "8080"),
        )
