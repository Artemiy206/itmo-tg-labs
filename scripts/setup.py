"""Локальная настройка. Секреты вводятся через окно или скрытый ввод терминала."""

import asyncio
import getpass
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramUnauthorizedError
from aiohttp import ClientSession
from dotenv import dotenv_values, set_key

from app.config import ConfigError, Settings
from app.llm import Client, ModelError
from app.telegram import create_bot

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("BOT_TOKEN", "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")


def read(path):
    if path.is_symlink():
        raise ConfigError("Ожидался обычный файл настроек.")
    return dotenv_values(path, interpolate=False)


def public(path):
    data = read(path)
    return {
        "token": bool(data.get("BOT_TOKEN")),
        "key": bool(data.get("LLM_API_KEY")),
        "url": data.get("LLM_BASE_URL") or "",
        "model": data.get("LLM_MODEL") or "",
    }


def save(path, inputs):
    old = read(path)
    changes = {key: inputs.get(key, "").strip() for key in FIELDS}
    changes = {k: v for k, v in changes.items() if v}
    if any(not v.isprintable() or any(c.isspace() for c in v) for v in changes.values()):
        raise ConfigError("В полях не должно быть пробелов и переносов строки.")
    if not changes:
        raise ConfigError("Заполните хотя бы одно поле.")
    if "LLM_BASE_URL" in changes:
        url = changes["LLM_BASE_URL"].rstrip("/").removesuffix("/chat/completions")
        changes["LLM_BASE_URL"] = url
        if (
            old.get("LLM_API_KEY")
            and url != (old.get("LLM_BASE_URL") or "").rstrip("/")
            and "LLM_API_KEY" not in changes
        ):
            raise ConfigError("При смене адреса введите ключ для нового API.")
    values = {**old, **changes}
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", values.get("BOT_TOKEN") or ""):
        raise ConfigError("Вставьте токен из @BotFather целиком.")
    if not values.get("POSTGRES_PASSWORD"):
        changes["POSTGRES_PASSWORD"] = secrets.token_urlsafe(24)
    if "TELEGRAM_PROXY_URL" not in old:
        changes["TELEGRAM_PROXY_URL"] = ""
    if any(key.startswith("LLM_") for key in changes):
        cfg = Settings.load(path, environ=changes)
        if urlsplit(cfg.llm_base_url).scheme != "https":
            raise ConfigError("Для внешнего API нужен адрес с https://.")
        if (
            cfg.llm_api_key in {cfg.bot_token, cfg.llm_model}
            or cfg.llm_model == cfg.bot_token
            or cfg.llm_api_key in cfg.llm_base_url
            or cfg.bot_token in cfg.llm_base_url
        ):
            raise ConfigError("Проверьте поля модели, токена и ключа.")
    # Меняем только заданные значения, никогда не обнуляем прежний пароль базы.
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".env.tmp-")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            if path.exists():
                file.write(path.read_bytes())
        for key, value in changes.items():
            set_key(tmp, key, value, quote_mode="always", encoding="utf-8")
        tmp.chmod(0o600)
        written = read(tmp)
        if any(written.get(key) != value for key, value in changes.items()):
            raise ConfigError("Не удалось сохранить значения без изменений.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return "Сохранено на этом компьютере."


async def check(path):
    return (await check_services(path))[1]


async def check_services(path):
    ready = False
    data = read(path)
    token = data.get("BOT_TOKEN") or ""
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ConfigError("Сначала сохраните токен Telegram.")
    complete = all(data.get(k) for k in FIELDS[1:])
    if complete:
        cfg = Settings.load(path, environ={})
    else:
        cfg = Settings(
            bot_token=token,
            postgres_password=data.get("POSTGRES_PASSWORD") or "",
            telegram_proxy_url=data.get("TELEGRAM_PROXY_URL") or "",
        )
    try:
        bot = create_bot(cfg)
        try:
            async with asyncio.timeout(15):
                await bot.get_me()
                webhook = await bot.get_webhook_info()
                telegram = "Telegram доступен."
                ready = not webhook.url
                if webhook.url:
                    telegram = "Telegram доступен. Для polling нужно отключить webhook."
        finally:
            await bot.session.close()
    except TelegramUnauthorizedError:
        telegram = "Telegram отклонил токен."
    except Exception:
        telegram = "Проверьте токен, сеть и прокси Telegram."
    if not complete:
        return ready, telegram + " Данные API пока не заполнены."
    if not cfg.llm_base_url.startswith("https://"):
        return ready, telegram + " Укажите HTTPS-адрес внешнего API."
    try:
        async with asyncio.timeout(35), ClientSession() as session:
            await Client(session, cfg).complete(
                [
                    {"role": "system", "content": "Answer very briefly."},
                    {"role": "user", "content": "Reply with OK."},
                ],
                0.3,
            )
        return ready, telegram + " Модель ответила."
    except TimeoutError:
        return ready, telegram + " Истекло время ожидания модели."
    except ModelError as exc:
        return ready, telegram + " " + (exc.detail or str(exc))
    except Exception:
        return ready, telegram + " Проверьте подключение к API."


def terminal(path, *, api_only=False):
    if not sys.stdin.isatty():
        raise ConfigError("Откройте настройку в интерактивном терминале.")
    print("Оставьте поле пустым, чтобы сохранить текущее значение.")
    values = {}
    if api_only:
        if not read(path).get("BOT_TOKEN"):
            raise ConfigError("Сначала сохраните токен через Setup.command.")
    else:
        values["BOT_TOKEN"] = getpass.getpass("Токен @BotFather (скрыт): ")
    if api_only or input("Настроить API сейчас? [y/N] ").strip().lower() in {"y", "да", "д"}:
        values.update(
            LLM_BASE_URL=input("Базовый HTTPS-адрес API: "),
            LLM_MODEL=input("Имя модели: "),
            LLM_API_KEY=getpass.getpass("Ключ API (скрыт): "),
        )
    return save(path, values)


def main(action):
    path = ROOT / ".env"
    try:
        if action == "status":
            print(json.dumps(public(path)))
        elif action == "ready":
            config = Settings.load(path)
            if not config.llm_base_url.startswith("https://"):
                raise ConfigError("Откройте Setup.command и укажите внешний HTTPS API.")
            print("Локальная конфигурация заполнена.")
        elif action == "save":
            print(save(path, json.load(sys.stdin)))
        elif action == "check":
            print(asyncio.run(check(path)))
        else:
            print(terminal(path, api_only=action == "api"))
        return 0
    except ConfigError as exc:
        print(str(exc))
    except (KeyboardInterrupt, EOFError):
        print("Настройка отменена.")
    except Exception:
        print("Ошибка настройки. Проверьте доступ к файлу .env.")
    return 1
