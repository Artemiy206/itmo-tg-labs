import re
from pathlib import Path

from app.mcp.contracts import Catalog, Document, Hit, Matches

ROOT = Path(__file__).parents[1] / "data/materials"


def corpus():
    for key in ("mcp", "context", "schema", "retry"):
        title, body = (ROOT / f"{key}.md").read_text(encoding="utf-8").split("\n", 1)
        yield Hit(id=key, title=title, excerpt=body.strip()[:600])


def catalog_data():
    return Catalog(documents=[Document(id=h.id, title=h.title) for h in corpus()])


def words(text):
    return {
        w[:5]
        for w in re.findall(r"\w{3,}", text.casefold())
        if w[:5]
        not in {
            "как",
            "что",
            "для",
            "матер",
            "объяс",
            "учебн",
            "найди",
            "какие",
            "консп",
            "докум",
            "при",
            "это",
            "один",
            "через",
            "после",
            "котор",
            "могут",
            "данны",
        }
    }


def search(args):
    tokens = words(args.query)
    scored = []
    for h in corpus():
        score = 4 * len(tokens & words(h.title)) + len(tokens & words(h.excerpt))
        if score:
            scored.append((score, h))
    scored.sort(key=lambda pair: -pair[0])
    return Matches(hits=[h for _, h in scored[: args.limit]]).model_dump()
