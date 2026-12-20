"""Подготовить приватный файл для передачи по SSH. Скрипт ничего не отправляет."""

import os
import secrets
import tempfile
from pathlib import Path

from app.config import ConfigError, Settings
from scripts.common import compose_quote
from scripts.setup import read

ROOT = Path(__file__).resolve().parents[1]


def prepare(root):
    source, target = root / ".env", root / ".env.server"
    read(source)
    config = Settings.load(source, environ={})
    if not config.llm_base_url.startswith("https://"):
        raise ConfigError("На сервере нужен внешний HTTPS-адрес API.")
    previous = read(target)
    if target.exists() and not previous.get("POSTGRES_PASSWORD"):
        raise ConfigError("В .env.server отсутствует прежний пароль базы. Проверьте файл.")
    # Для сервера создаём отдельный пароль. При обновлении сохраняем его.
    values = {
        "BOT_TOKEN": config.bot_token,
        "LLM_BASE_URL": config.llm_base_url,
        "LLM_MODEL": config.llm_model,
        "LLM_API_KEY": config.llm_api_key,
        "LLM_TIMEOUT": config.llm_timeout,
        "MAX_TOKENS": config.max_tokens,
        "CONTEXT_CHARS": config.context_chars,
        "HISTORY_MESSAGES": config.history_messages,
        "POSTGRES_PASSWORD": previous.get("POSTGRES_PASSWORD") or secrets.token_urlsafe(24),
        "POSTGRES_DB": previous.get("POSTGRES_DB") or "bot",
        "POSTGRES_USER": previous.get("POSTGRES_USER") or "bot",
        "TELEGRAM_PROXY_URL": previous.get("TELEGRAM_PROXY_URL") or "",
    }
    if any(not str(v).isprintable() or "\\" in str(v) for v in values.values()):
        raise ConfigError("Недопустимый символ в настройках Compose.")
    fd, filename = tempfile.mkstemp(prefix=".env.server-", dir=root)
    tmp = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            for k, v in values.items():
                print(f"{k}={compose_quote(str(v))}", file=file)
        Settings.load(tmp, environ={})
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    try:
        prepare(ROOT)
        print("Подготовлен .env.server. Передавайте отдельно от архива только через SSH.")
    except ConfigError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Ошибка подготовки .env.server. Проверьте файлы настроек.") from None
