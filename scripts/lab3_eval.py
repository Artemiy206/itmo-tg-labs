"""Изолированное измерение Router. Никаких внешних действий."""

import asyncio
import json
import sys
from pathlib import Path
from time import monotonic

from app.agent.router import RULES, checked, local


def run(path, prior=None, extra=""):
    data = json.loads(Path("docs/evaluation/lab3-routing.json").read_text(encoding="utf-8"))
    rows = []
    previous = json.loads(Path(prior).read_text(encoding="utf-8"))["rows"] if prior else []
    for i, c in enumerate(data["cases"]):
        if prior and previous[i]["correct"]:
            rows.append(previous[i])
        else:
            start = monotonic()
            raw, tin, tout = asyncio.run(local(c["query"], RULES + extra))
            d = checked(raw)
            rows.append(
                dict(
                    **c,
                    **d.model_dump(),
                    raw=raw,
                    tools=[],
                    duration_ms=round((monotonic() - start) * 1000),
                    input_tokens=tin,
                    output_tokens=tout,
                    correct=d.target == c["expected_target"],
                )
            )
            print(c["id"], d, flush=True)
        path.write_text(
            json.dumps(
                dict(
                    context=data["evaluation_context"],
                    model="Ternary-Bonsai-2.5-27B-Q2_0.gguf",
                    temperature=0,
                    seed=42,
                    extra=extra,
                    correct=sum(r["correct"] for r in rows),
                    rows=rows,
                ),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    run(Path(sys.argv[1]), *sys.argv[2:])
