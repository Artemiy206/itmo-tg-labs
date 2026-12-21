"""Проверить новый ключ на коротком запросе и только потом сменить провайдера."""

import asyncio
import getpass
import sys
from dataclasses import replace

from aiohttp import ClientSession

from app.config import ConfigError, Settings
from app.llm import Client, ModelError
from scripts.setup import ROOT, read, save

URL = "https://api.groq.com/openai/v1"
MODEL = "qwen/qwen3.8-27b"


async def switch(path, key):
    old = read(path)
    if not key.startswith("gsk_") or not key.isascii() or not key.isprintable() or " " in key:
        raise ConfigError("Нужен ключ Groq с префиксом gsk_.")
    if key == old.get("BOT_TOKEN") or (
        key == old.get("LLM_API_KEY") and old.get("LLM_BASE_URL") != URL
    ):
        raise ConfigError("Для Groq нужен отдельный ключ.")
    changes = {"LLM_BASE_URL": URL, "LLM_MODEL": MODEL, "LLM_API_KEY": key}
    cfg = replace(Settings.load(path, environ=changes), max_tokens=32, llm_timeout=38)
    async with asyncio.timeout(40), ClientSession() as session:
        await Client(session, cfg).complete([{"role": "user", "content": "Reply with OK."}], 0.3)
    if read(path) != old:
        raise ConfigError("Настройки изменились во время проверки. Повторите запуск.")
    save(path, changes)


def main():
    path = ROOT / ".env"
    try:
        if not sys.stdin.isatty():
            raise ConfigError("Запустите Groq.command в Терминале.")
        print("Ключ Groq можно создать на https://console.groq.com/keys")
        key = getpass.getpass("Вставьте ключ Groq и нажмите Enter (ввод скрыт): ").strip()
        print(f"Проверяю {MODEL}…", flush=True)
        asyncio.run(switch(path, key))
        print("Qwen ответила. Настройки Groq сохранены локально.")
        return 0
    except ModelError as error:
        print(error.detail or str(error))
        if error.detail.startswith("HTTP 429."):
            try:
                (ROOT / "runs").mkdir(exist_ok=True)
                (ROOT / "runs" / "groq.log").write_text(error.detail + "\n", encoding="utf-8")
            except OSError:
                pass
    except ConfigError as error:
        print(str(error))
    except (KeyboardInterrupt, EOFError):
        print("Ввод отменён.")
    except Exception:
        print("Проверка Groq не завершена. Проверьте сеть и настройки.")
    print("Переключение не выполнено.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
