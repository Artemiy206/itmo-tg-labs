"""Запуск 12 независимых проб и сравнения двух инструкций."""

import asyncio
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean

from aiohttp import ClientSession

from app.assistant import TEMPERATURES, Assistant
from app.config import ConfigError, Settings
from app.db import create_pool
from app.llm import Client, ModelError
from app.logging_setup import configure_logging
from app.prompts import PROMPTS
from app.storage import Storage

QUESTION = "Объясни принцип очереди FIFO через бытовую аналогию."
WEAK = "Объясняй."
CRITERIA = (
    "Ровно две непустые строки «Идея: …» и «Пример: …». "
    "Нужны понятная аналогия из быта и верное правило: первым выходит тот, кто вошёл первым. "
    "Проверить вручную, что пример не подменяет очередь стеком и не противоречит правилу."
)


def assess(text):
    valid = bool(re.fullmatch(r"Идея: \S[^\n]*\nПример: \S[^\n]*", text.strip()))
    excerpt = text.split("Пример:")[-1].strip().replace("|", "/").replace("\n", " ")
    return valid, excerpt[:85] + ("…" if len(excerpt) > 85 else "")


def summary(rows):
    lines = [
        "# Очередь FIFO. Результаты эксперимента",
        f"Дата и время первого обращения — {rows[0]['time']}. Модель — {rows[0]['model']}.",
        f"Запрос — {QUESTION}",
        f"Инструкция /study — {PROMPTS['study']}",
        f"Критерии до запуска — {CRITERIA}",
        f"Chat Completions, max_tokens = {rows[0]['max_tokens']}. "
        "Перед каждой пробой выполнен /reset. Другие параметры провайдера не менялись.",
        "В таблице 1 показаны все ответы. Токены указаны как вход / выход / всего. "
        "Прочерк означает отсутствие данных. Фрагменты примеров приводятся дословно.",
        "Таблица 1. Влияние температуры\n\n"
        "| № | T | Знаков | Формат | Токены | Фрагмент |\n|---|---|---|---|---|---|",
    ]
    for row in rows[:12]:
        usage = row["usage"]
        tokens = "/".join(
            str(usage.get(k, "—")) for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        )
        lines[-1] += (
            f"\n| {row['number']} | {row['temperature']} | {row['length']} | "
            f"{'да' if row['format'] else 'нет'} | {tokens} | {row['example']} |"
        )
    lines.append("## Сопоставление серий")
    scores = {}
    for temp in TEMPERATURES:
        group = [r for r in rows[:12] if r["temperature"] == temp]
        unique = len(Counter(r["text"] for r in group))
        formatted = sum(r["format"] for r in group)
        lengths = [r["length"] for r in group]
        scores[temp] = (formatted, -unique, -float(temp))
        lines.append(
            f"При T = {temp} различных текстов {unique}/3, формат соблюдён {formatted}/3. "
            f"Длина от {min(lengths)} до {max(lengths)}, в среднем {mean(lengths):.1f} знака."
        )
    best = max(scores, key=scores.get)
    lines.append(
        f"По соблюдению формы и повторяемости лидирует T = {best}. При равенстве выбрана "
        "меньшая температура. Это формальный ориентир для учебного режима. Три повтора "
        "на одном вопросе не доказывают превосходства модели или фактической точности."
    )
    lines.append("## Сравнение инструкций при T = 0.3")
    for row in rows[12:]:
        lines.append(
            f"Инструкция «{row['prompt']}». Длина {row['length']}, "
            f"формат {'соблюдён' if row['format'] else 'нарушен'}.\n\n"
            + "\n".join("> " + line for line in row["text"].splitlines())
        )
    lines.append(
        "Уточнённая инструкция задаёт роль, уровень читателя, конкретную задачу и две "
        "проверяемые строки. Разница двух генераций может быть случайной."
    )
    return "\n\n".join(lines) + "\n"


async def run(cfg, directory):
    pool = await create_pool(cfg)
    try:
        storage = Storage(pool)
        await storage.initialize()
        async with ClientSession() as session:
            client = Client(session, cfg)
            assistant = Assistant(storage, client, cfg)
            # Решение принимает только личные чаты, их идентификаторы положительны.
            chat = -int(datetime.now().timestamp() * 1_000_000)
            plan = [(t, PROMPTS["study"]) for t in TEMPERATURES for _ in range(3)]
            plan += [("0.3", WEAK), ("0.3", PROMPTS["study"])]
            rows = []
            await assistant.command(chat, "/study")
            try:
                for number, (temp, prompt) in enumerate(plan, 1):
                    await assistant.command(chat, f"/settings {temp}")
                    await assistant.command(chat, "/reset")
                    now = datetime.now().astimezone().isoformat(timespec="seconds")
                    if prompt == WEAK:
                        reply = await client.complete(
                            [
                                {"role": "system", "content": prompt},
                                {"role": "user", "content": QUESTION},
                            ],
                            float(temp),
                        )
                    else:
                        reply = await assistant.ask(chat, QUESTION)
                    valid, example = assess(reply.text)
                    row = {
                        "number": number,
                        "time": now,
                        "temperature": temp,
                        "model": cfg.llm_model,
                        "max_tokens": cfg.max_tokens,
                        "prompt": prompt,
                        "question": QUESTION,
                        "text": reply.text,
                        "length": len(reply.text),
                        "format": valid,
                        "example": example,
                        "usage": {k: v for k, v in reply.usage.items() if isinstance(v, int)},
                    }
                    rows.append(row)
                    with (directory / "responses.jsonl").open("a", encoding="utf-8") as file:
                        print(json.dumps(row, ensure_ascii=False), file=file)
                    print(f"{number}/14", flush=True)
            finally:
                await pool.execute("DELETE FROM profiles WHERE chat_id = $1", chat)
            (directory / "results.md").write_text(summary(rows), encoding="utf-8")
    finally:
        await pool.close()


def main():
    try:
        cfg = Settings.load()
        configure_logging(cfg)
        directory = Path("runs") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        directory.mkdir(parents=True)
        (directory / "criteria.txt").write_text(CRITERIA, encoding="utf-8")
        print(f"Каталог результатов — {directory}")
        asyncio.run(run(cfg, directory))
    except (ConfigError, ModelError) as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit(
            f"Проверка прервана ({type(error).__name__}). Проверьте БД и API."
        ) from None


if __name__ == "__main__":
    main()
