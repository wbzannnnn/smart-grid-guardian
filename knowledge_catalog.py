"""Load locally authored document-review cards with their public reference locators."""
from pathlib import Path
from urllib.parse import urlsplit
import json

from builtin_regulations import BUILTIN_DOCS as LEGACY_DOCS

CATALOG = Path(__file__).with_name("knowledge") / "reference_cards.json"
KINDS = {"reference": "资料核对卡", "user": "自定义资料", "builtin": "原版演示"}


def official_url(url):
    """Only the packaged public reference catalogue supplies web destinations."""
    try:
        parsed = urlsplit(url or "")
        return bool(parsed.scheme == "https" and parsed.hostname and parsed.hostname.endswith(".gov.cn")
                    and not parsed.username and not parsed.password and parsed.port in (None, 443))
    except (ValueError, TypeError):
        return False


def load_references():
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    docs, ids, titles = [], set(), set()
    for card in data["cards"]:
        meta = data["sources"][card["source"]]
        if not official_url(meta["url"]) or (meta.get("index") and not official_url(meta["index"])):
            raise ValueError("知识卡来源链接不符合要求")
        if card["id"] in ids or card["title"] in titles:
            raise ValueError("知识卡编号或标题重复")
        ids.add(card["id"])
        titles.add(card["title"])
        docs.append({
            "id": card["id"], "category": card["category"], "title": card["title"],
            "content": card["content"], "source": "reference", "keywords": card["keywords"],
            "reference": {**meta, "locator": card["locator"], "edition": data["edition"],
                          "page": card.get("page")},
        })
    return docs


REFERENCE_DOCS = load_references()

# Historical demos remain browsable but are excluded from live retrieval.
WORKSPACE_DOCS = REFERENCE_DOCS + LEGACY_DOCS
