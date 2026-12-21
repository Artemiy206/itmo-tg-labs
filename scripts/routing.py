"""Локальная структурированная оценка без Telegram, сети и действий записи."""

import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from app.agent.routing import DECISION
from app.agent.structured import ENDPOINT, payload
from app.mcp.contracts import Fault, normalize


def decide(now, tz, query, change):
    request = Request(
        ENDPOINT,
        data=json.dumps(payload(now, tz, query, change)).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=240) as response:
        raw = json.load(response)["content"].strip()
    return parse(raw, tz, now)


def parse(raw, tz, now):
    try:
        decision = DECISION.validate_json(raw)
        args = decision.model_dump(exclude={"action"})
        if decision.action == "add_reminder":
            args = normalize(decision, tz, now)
        return decision.action, args, raw
    except (Fault, ValueError, OverflowError):
        return "invalid", {}, raw


def evaluate(model, output, previous=None, change=""):
    data = json.loads(Path("docs/evaluation/lab2-routing.json").read_text(encoding="utf-8"))
    context = data["evaluation_context"]
    now = datetime.fromisoformat(context["now"])
    old = []
    output.parent.mkdir(exist_ok=True, parents=True)
    if previous:
        prior = json.loads(previous.read_text(encoding="utf-8"))
        if (
            previous.resolve() == output.resolve()
            or prior["context"] != context
            or prior["model"] != model.name
        ):
            raise ValueError("Нужны отдельный файл и совпадающие модель и время.")
        verify(prior, data)
        old = prior["results"]
    rows = []
    for i, c in enumerate(data["cases"]):
        if old and old[i]["ok"]:
            rows.append(old[i])
        else:
            action, args, raw = decide(now, context["timezone"], c["query"], change)
            match = action == c["expected_action"]
            good = match and args == c["expected_arguments"]
            rows.append(dict(**c, action=action, arguments=args, raw=raw, match=match, ok=good))
            print(c["id"], action, args, good, flush=True)
        record = dict(
            model=model.name,
            context=context,
            temperature=0,
            seed=42,
            change=change,
            results=rows,
            routing=sum(r["match"] for r in rows),
            arguments=sum(r["ok"] and bool(r["expected_arguments"]) for r in rows),
        )
        output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    verify(record, data)


def verify(record, data):
    context = data["evaluation_context"]
    now = datetime.fromisoformat(context["now"])
    routing = arguments = 0
    for row, case in zip(record["results"], data["cases"], strict=True):
        action, args, _ = parse(row["raw"], context["timezone"], now)
        match = action == case["expected_action"]
        good = match and args == case["expected_arguments"]
        if row != dict(**case, action=action, arguments=args, raw=row["raw"], match=match, ok=good):
            raise ValueError(case["id"])
        routing += match
        arguments += good and bool(case["expected_arguments"])
    if (routing, arguments) != (record["routing"], record["arguments"]) or record[
        "context"
    ] != context:
        raise ValueError("Расхождение результатов")
    print(f"routing {routing}/12, arguments {arguments}/9")


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify"]:
        data = json.loads(Path("docs/evaluation/lab2-routing.json").read_text(encoding="utf-8"))
        for name in ("baseline", "revised"):
            verify(
                json.loads(Path(f"docs/results/lab2/{name}.json").read_text(encoding="utf-8")), data
            )
        sys.exit(0)
    evaluate(
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        Path(sys.argv[3]) if len(sys.argv) > 3 else None,
        sys.argv[4] if len(sys.argv) > 4 else "",
    )
