"""Проверка бесплатного маршрута TokenRouter перед локальным запуском."""

import asyncio
import getpass
import os
import sys

from app.config import ConfigError, Settings
from scripts.setup import ROOT, check_services, read, save

URL = "https://api.tokenrouter.com/v1"
MODEL = "deepseek/deepseek-v4.1-flash-1214-free"


def configure(path, replace=False):
    data = read(path)
    if not data.get("BOT_TOKEN"):
        raise ConfigError("Сначала укажите токен Telegram через Setup.command.")
    if data.get("LLM_API_KEY") and data.get("LLM_BASE_URL") != URL and not replace:
        raise ConfigError("Уже задан другой провайдер. Для смены ключа используйте --new-key.")
    if replace or not data.get("LLM_API_KEY"):
        if not sys.stdin.isatty():
            raise ConfigError("Для скрытого ввода откройте TokenRouter.command в Терминале.")
        print("Ключ можно создать на https://www.tokenrouter.com/console/token")
        key = getpass.getpass("Вставьте ключ TokenRouter и нажмите Enter (ввод скрыт): ").strip()
        if not key:
            raise ConfigError("Пустой ключ. Настройки не изменены.")
        save(path, {"LLM_BASE_URL": URL, "LLM_MODEL": MODEL, "LLM_API_KEY": key})
    cfg = Settings.load(path, environ={})
    if cfg.llm_base_url != URL or cfg.llm_model != MODEL:
        raise ConfigError("В настройках выбран другой маршрут. Проверьте Setup.command.")
    if any(os.getenv(k, v) != v for k, v in read(path).items() if v is not None):
        raise ConfigError("Переменные оболочки расходятся с .env. Откройте чистый терминал.")


def main():
    try:
        path = ROOT / ".env"
        configure(path, "--new-key" in sys.argv)
        print(f"Проверяю Telegram и {MODEL}…", flush=True)
        ready, result = asyncio.run(check_services(path))
        print(result)
        try:
            (ROOT / "runs").mkdir(exist_ok=True)
            (ROOT / "runs" / "preflight.log").write_text(result + "\n", encoding="utf-8")
        except OSError:
            pass
        if not ready:
            return 1
        if not result.endswith("Модель ответила."):
            print("Запускаю бота. Следующий вопрос снова обратится к модели.")
        return 0
    except (ConfigError, KeyboardInterrupt, EOFError) as error:
        print(str(error) if isinstance(error, ConfigError) else "Ввод отменён.")
    except Exception:
        print("Не удалось выполнить проверку. Проверьте настройки и сеть.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
