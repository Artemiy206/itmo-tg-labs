# Проверки от 20.12.2026

Окружение — macOS arm64, Python 3.12.14. Установлены зависимости из requirements-dev.txt с constraints.txt. Внешние вызовы в pytest заменены контролируемыми ответами.

| Команда | Наблюдение |
|---|---|
| python -m pytest -q tests/test_assistant.py | 31 passed |
| python -m pytest -q --tb=short | 70 passed, 2 skipped, 2 errors |
| python -m ruff check . | All checks passed! |
| python -m ruff format --check . | Форматирование соответствует настройкам |
| python -m pip check | No broken requirements found. |

В исходном шаблоне в той же среде 38 passed, 1 skipped, 2 errors. Обе ошибки возникли в фикстуре unused_tcp_port при bind на 127.0.0.1. Они относятся к test_http_health_returns_503_then_200 и test_http_proxy_receives_connect_and_failure_has_no_direct_fallback. Среда не позволила открыть порт. Два теста с маркером integration пропущены без RUN_INTEGRATION=1. Docker Engine был остановлен.

Дополнительно Storage проверен с временной файловой БД PostgreSQL 17.5 в PGlite 0.3.16. Тестовый адаптер передавал SQL из Python через стандартный ввод в PGlite. Инициализация схемы, два чата, параметр с апострофом, LIMIT, закрытие и повторное открытие, порядок, настройки, очистка и переключение режима отработали корректно. Этот прогон не проверяет сетевой драйвер asyncpg. Для воспроизведения тех же основных сценариев с asyncpg и PostgreSQL 16 есть tests/test_integration.py.

## Данные модели

- criteria.txt фиксирует условия до начала серии.
- cli-original.jsonl содержит 14 записей первого парсера со служебным суффиксом CLI. Поля length и format в этом файле учитывали суффикс и для анализа не используются.
- responses.jsonl содержит те же 14 записей после удаления конечного [end of text] и пересчёта length и format. Пробы 1–12 проверяют температуру, 13–14 сравнивают инструкции. Поле prompt содержит системный текст, пары демонстраций для полной инструкции приведены в app/prompts.py. Числа prompt и decode внутри usage получены из prompt eval time и eval time в выводе llama.cpp. При температуре 0.0 использован жадный выбор, 4294967295 — служебное значение seed.
- modes.jsonl содержит дополнительные обращения к той же модели в /study и /quiz при 0.3. Вызовы шли через Assistant.ask и LocalModel. Они не входят в таблицу 12 переводов.

Служебные команды /reset и /settings в локальной серии выполнял Assistant.command на одном изолированном тестовом профиле. Действующий Telegram-токен не использовался. Демонстрация двух аккаунтов, реальный polling, HTTP-вызов модели и интеграционные проверки с контейнером остаются отдельными этапами.
