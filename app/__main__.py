import argparse
import asyncio
import logging

from aiogram import Dispatcher
from aiohttp import ClientSession

from app.agent.delivery import Delivery
from app.agent.store import MIGRATION, Store
from app.agent.supervisor import Supervisor
from app.config import ConfigError, Settings
from app.db import create_pool
from app.handlers.chat import make_router
from app.health import HealthState, start_health_server
from app.llm import Client
from app.logging_setup import configure_logging
from app.mcp.client import Bridge, supervise
from app.storage import Storage
from app.telegram import create_bot

logger = logging.getLogger("app")


async def run(settings: Settings) -> None:
    state = HealthState()
    bot = create_bot(settings)
    delivery = None
    worker = None
    runner = None
    session = None
    try:
        state.pool = await create_pool(settings)
        logger.info("PostgreSQL подключён: SELECT 1 выполнен.")
        # Начальная проверка токена и маршрута через прокси ограничена по времени.
        async with asyncio.timeout(30):
            me = await bot.get_me()
            webhook = await bot.get_webhook_info()
        if webhook.url:
            raise ConfigError(
                "У бота установлен webhook. Удалите его перед запуском polling "
                "или используйте отдельного учебного бота."
            )
        logger.info("Telegram доступен. Бот @%s запускает polling.", me.username)
        storage = Storage(state.pool)
        await storage.initialize()
        session = ClientSession()
        await state.pool.execute(MIGRATION)
        bridge = Bridge()
        ready = asyncio.Event()
        worker = asyncio.create_task(supervise(bridge, settings, ready))
        try:
            await asyncio.wait_for(ready.wait(), timeout=15)
        except TimeoutError:
            logger.warning("MCP initialization timed out")
        assistant = Supervisor(
            storage, Client(session, settings), settings, Store(state.pool), bridge
        )
        delivery = asyncio.create_task(Delivery(state.pool, bridge, bot.send_message).run())
        dispatcher = Dispatcher()
        dispatcher.include_router(make_router())
        runner = await start_health_server(state, settings.health_port)
        state.polling_task = asyncio.create_task(
            dispatcher.start_polling(
                bot,
                assistant=assistant,
                allowed_updates=dispatcher.resolve_used_update_types(),
                close_bot_session=False,
            )
        )
        state.initialized = True
        await state.polling_task
    finally:
        state.initialized = False
        if state.polling_task and not state.polling_task.done():
            state.polling_task.cancel()
            await asyncio.gather(state.polling_task, return_exceptions=True)
        if delivery:
            delivery.cancel()
            await asyncio.gather(delivery, return_exceptions=True)
        if worker:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        if runner:
            await runner.cleanup()
        if session is not None:
            await session.close()
        await bot.session.close()
        if state.pool:
            try:
                async with asyncio.timeout(10):
                    await state.pool.close()
            except TimeoutError:
                state.pool.terminate()


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-ассистент студента")
    parser.add_argument("--env-file", default=".env")
    args = parser.parse_args()
    try:
        settings = Settings.load(args.env_file)
    except ConfigError as exc:
        print(str(exc))
        return 1
    configure_logging(settings)
    try:
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        logger.info("Бот остановлен.")
    except Exception:
        logger.exception("Не удалось запустить бот. Проверьте БД, токен и прокси.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
