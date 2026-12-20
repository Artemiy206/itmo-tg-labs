"""Изолированное измерение на локальной модели через llama.cpp без HTTP и БД."""

import asyncio
import json
import re
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from app.assistant import TEMPERATURES, Assistant
from app.config import Settings
from app.llm import Reply
from app.prompts import PROMPTS
from app.storage import Profile

QUESTION = "На английский для кнопки запуска игры, 1–2 слова: «Поехали!»"
WEAK = "Переводи."
CRITERIA = (
    "Одна строка, одно или два английских слова без кавычек, объяснений и разметки. "
    "Допустимы апостроф и завершающий восклицательный знак. "
    "Смысл — начать игру, тон — живой призыв. Оценить пригодность для кнопки, "
    "естественность и отсутствие добавленных условий."
)


class Trial:
    """Ровно один синтетический диалог на время серии."""

    def __init__(self):
        self.state = Profile()
        self.turns = []

    async def profile(self, chat):
        return self.state

    async def switch(self, chat, mode):
        self.state = replace(self.state, mode=mode)
        await self.reset(chat)

    async def set_temperature(self, chat, value):
        self.state = replace(self.state, temperature=value)

    async def reset(self, chat):
        self.turns.clear()

    async def history(self, chat, limit):
        return self.turns[-limit:]

    async def save(self, chat, question, answer):
        self.turns.append((question, answer))


class LocalModel:
    def __init__(self, path):
        self.path = path

    async def complete(self, messages, temperature):
        prompt = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
        prompt += "<|im_start|>assistant\n<think>\n\n</think>\n\n"
        cmd = [
            "llama-completion",
            "-m",
            str(self.path),
            "--device",
            "none",
            "-ngl",
            "0",
            "--no-warmup",
            "--load-mode",
            "none",
            "-c",
            "1024",
            "-n",
            "32",
            "-no-cnv",
            "--no-display-prompt",
            "--temp",
            str(temperature),
            "--top-p",
            "0.8",
            "--top-k",
            "20",
            "--min-p",
            "0",
            "--no-escape",
            "-p",
            prompt,
        ]
        run = await asyncio.to_thread(
            subprocess.run,
            cmd,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            check=False,
            timeout=600,
        )
        if run.returncode:
            raise RuntimeError("Ошибка локальной модели")
        usage = {}
        for label, key in [("prompt eval", "prompt"), ("       eval", "decode")]:
            match = re.search(label + r" time\s*=.*?/\s*(\d+)", run.stderr)
            if match:
                usage[key] = int(match[1])
        seed = re.search(r"sampler seed: (\d+)", run.stderr)
        if seed:
            usage["seed"] = int(seed[1])
        answer = run.stdout.strip().removesuffix("[end of text]").rstrip()
        if not answer:
            raise ValueError("Нет ответа")
        return Reply(answer, usage)


def valid(text):
    word = r"[A-Za-z]+(?:['’][A-Za-z]+)?"
    return bool(re.fullmatch(rf"{word}(?: {word})?!?", text))


async def main(model):
    directory = Path("runs") / datetime.now().strftime("local-%Y%m%d-%H%M%S")
    directory.mkdir(parents=True)
    (directory / "criteria.txt").write_text(CRITERIA, encoding="utf-8")
    print(directory, flush=True)
    config = Settings(bot_token="", postgres_password="", llm_model=model.name, max_tokens=32)
    bot = Assistant(Trial(), LocalModel(model), config)
    await bot.command(1, "/translate")
    plan = [(t, PROMPTS["translate"]) for t in TEMPERATURES for _ in range(3)]
    plan.extend([("0.3", WEAK), ("0.3", PROMPTS["translate"])])
    for i, (temp, prompt) in enumerate(plan, 1):
        await bot.command(1, f"/settings {temp}")
        await bot.command(1, "/reset")
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        if prompt == WEAK:
            answer = await bot.client.complete(
                [{"role": "system", "content": prompt}, {"role": "user", "content": QUESTION}],
                float(temp),
            )
        else:
            answer = await bot.ask(1, QUESTION)
        row = dict(
            number=i,
            time=now,
            temperature=temp,
            model=model.name,
            prompt=prompt,
            question=QUESTION,
            text=answer.text,
            length=len(answer.text),
            format=valid(answer.text),
            usage=answer.usage,
        )
        with (directory / "responses.jsonl").open("a", encoding="utf-8") as file:
            print(json.dumps(row, ensure_ascii=False), file=file)
        print(i, temp, repr(answer.text), answer.usage, flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
