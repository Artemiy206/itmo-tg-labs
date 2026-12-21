"""Строгая схема для локального completion API без нативных вызовов."""

import json
from uuid import uuid4

import aiohttp

from app.agent.routing import DECISION, instruction
from app.llm import ModelError

ENDPOINT = "http://127.0.0.1:19374/completion"


def payload(now, tz, query, change="action-first"):
    rules = instruction(now, tz)
    schema = DECISION.json_schema()
    if change == "action-first":
        for variant in schema["$defs"].values():
            fields = variant["properties"]
            variant["properties"] = {"action": fields["action"], **fields}
            variant["required"] = list(variant["properties"])
    else:
        rules += change
    prompt = (
        f"<|im_start|>system\n{rules}\n"
        "Ответь одним JSON. Первое поле action, затем поля действия прямо в объекте."
        f"<|im_end|>\n<|im_start|>user\n{query}<|im_end|>\n<|im_start|>assistant\n"
        "<think>\n\n</think>\n\n"
    )
    return dict(
        prompt=prompt, json_schema=schema, n_predict=140, temperature=0, seed=42, cache_prompt=True
    )


async def select(now, tz, text):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=150)) as session:
            async with session.post(
                ENDPOINT, json=payload(now, tz, text), allow_redirects=False
            ) as r:
                r.raise_for_status()
                return DECISION.validate_json((await r.json())["content"])
    except (TimeoutError, aiohttp.ClientError, KeyError, TypeError, ValueError) as e:
        raise ModelError("Не удалось получить решение локальной модели.") from e


def envelope(decision):
    return {
        "tool_calls": [
            {
                "id": "call_" + uuid4().hex[:12],
                "type": "function",
                "function": {
                    "name": decision.action,
                    "arguments": json.dumps(
                        decision.model_dump(exclude={"action"}), ensure_ascii=False
                    ),
                },
            }
        ]
    }
