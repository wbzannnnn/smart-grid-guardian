"""SQLite-backed RAG with a shared document/query TF-IDF vocabulary.

Indexes are derived in memory from SQLite; no pickle or stale on-disk vectors.
Each operation reads a database snapshot so other sessions' edits are visible.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import logging
import unicodedata
import re
import sqlite3
import threading
from uuid import uuid4

import numpy as np

logger = logging.getLogger(__name__)


def normalize(text):
    return unicodedata.normalize("NFKC", str(text)).casefold().strip()


def _unpack(row):
    doc = dict(row)
    metadata = json.loads(doc.pop("metadata") or "{}")
    if doc["source"] == "reference":
        doc["reference"] = metadata["reference"]
        doc["keywords"] = metadata["keywords"]
    elif doc["source"] == "user":
        doc["origin"] = metadata.get("origin", "")
    return doc


def _matches(term, text):
    # Avoid matching CT in 'react' or PT in 'prompt'.
    if term.isascii():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text))
    return term in text


# Additional user phrasing. Only explicitly matched concepts expand the search.
_ALIASES = {
    "二次设备": "二次系统", "继保压板": "保护压板", "隔刀": "隔离开关",
    "停电流程": "倒闸操作步骤", "送电流程": "倒闸操作步骤", "两票的区别": "两票区别",
}
_SECTION = re.compile(r"(?<![\d.])\d{1,2}(?:\.\d{1,2}){1,3}(?![\d.])")


def expand_query(query):
    text = normalize(query)
    return " ".join([text] + [value for key, value in _ALIASES.items() if key in text and value not in text])


def section_match(doc, query):
    ref = doc.get("reference")
    if not ref or "." not in query:
        return False
    locator = normalize(ref["locator"])
    return any(re.search(r"(?<![\d.])" + re.escape(number) + r"(?![\d.])", locator)
               for number in _SECTION.findall(query))


def matching_keywords(doc, query):
    text = expand_query(query)
    return [word for word in doc.get("keywords", ()) if _matches(normalize(word), text)]


def tokenize(text):
    text = normalize(text)
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    for segment in re.findall(r"[\u4e00-\u9fff]+", text):
        tokens.extend(segment[i:i + size] for size in (1, 2, 3)
                      for i in range(len(segment) - size + 1))
    return tokens


class KnowledgeBase:
    def __init__(self, api_key, base_url, *, db_path, builtin_docs=()):
        self.api_key, self.base_url = api_key, base_url
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._docs = []
        self._signature = None
        self._llm_vectors = None
        self._embedder = None
        self._embedding_failed = False
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TABLE IF NOT EXISTS docs (
                id TEXT PRIMARY KEY, category TEXT, title TEXT, content TEXT,
                source TEXT DEFAULT 'builtin', created_at TEXT, metadata TEXT NOT NULL DEFAULT '{}')""")
            if "metadata" not in {column["name"] for column in conn.execute("PRAGMA table_info(docs)")}:
                conn.execute("ALTER TABLE docs ADD COLUMN metadata TEXT NOT NULL DEFAULT '{}'")
            conn.execute("""UPDATE docs SET content=replace(content,'隔achen关','隔离开关')
                            WHERE id='r010' AND source='builtin' AND instr(content,'隔achen关')>0""")
            now = datetime.now().isoformat()
            for doc in builtin_docs:
                source = doc.get("source", "builtin")
                if source not in ("builtin", "reference"):
                    raise ValueError("无效的内置资料来源")
                metadata = {k: doc[k] for k in ("reference", "keywords") if k in doc}
                # Only update rows owned by the packaged catalogue, preserving user data
                # and creation times. Existing report snapshots live in a separate database.
                conn.execute("""INSERT INTO docs (id,category,title,content,source,created_at,metadata)
                                VALUES (?,?,?,?,?,?,?)
                                ON CONFLICT(id) DO UPDATE SET
                                    category=excluded.category, title=excluded.title,
                                    content=excluded.content, metadata=excluded.metadata
                                WHERE docs.source='reference' AND excluded.source='reference'
                                  AND (docs.category,docs.title,docs.content,docs.metadata)
                                   IS NOT (excluded.category,excluded.title,excluded.content,excluded.metadata)""",
                             (doc["id"], doc["category"], doc["title"], doc["content"], source, now,
                              json.dumps(metadata, ensure_ascii=False, sort_keys=True)))
        self._refresh()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _refresh(self):
        with closing(self._connect()) as conn:
            signature = tuple(conn.execute("SELECT * FROM docs ORDER BY id"))
        if signature == self._signature:
            return
        docs = [_unpack(row) for row in signature]
        # Keep old fixtures readable, but never treat them as live reference material.
        if any(d["source"] == "reference" for d in docs):
            docs = [d for d in docs if d["source"] != "builtin"]
        self._docs = docs
        self._llm_vectors = None
        self._embedding_failed = False
        counts = []
        for doc in docs:
            tokens = [doc["title"], doc["title"], doc["content"], *doc.get("keywords", ())]
            counts.append(Counter(tokenize(" ".join(tokens))))
        # Sparse postings avoid allocating documents × vocabulary for a large import.
        frequencies = Counter(word for doc in counts for word in doc)
        self._idf = {word: float(np.log((1 + len(docs)) / (1 + count)) + 1)
                     for word, count in frequencies.items()}
        postings = {}
        for index, counter in enumerate(counts):
            weights = self._weights(counter)
            for word, weight in weights.items():
                postings.setdefault(word, []).append((index, weight))
        self._postings = postings
        self._signature = signature

    def _weights(self, counter):
        weights = {w: (1 + np.log(c)) * self._idf[w] * (0.22 if len(w) == 1 else 1) for w, c in counter.items() if w in self._idf}
        norm = sum(v * v for v in weights.values()) ** 0.5 or 1.0
        return {w: v / norm for w, v in weights.items()}

    def search(self, query, top_k=5, use_llm_embed=False):
        if not str(query).strip() or top_k <= 0:
            return []
        with self._lock:
            self._refresh()
            if not self._docs:
                return []
            scores = None
            if use_llm_embed and self.api_key and not self._embedding_failed:
                try:
                    if self._embedder is None:
                        from langchain_openai import OpenAIEmbeddings
                        self._embedder = OpenAIEmbeddings(model="text-embedding-3-small",
                            api_key=self.api_key, base_url=self.base_url, request_timeout=20, max_retries=0)
                    if self._llm_vectors is None:
                        vectors = np.asarray(self._embedder.embed_documents(
                            [f"{d['title']} {d['content']}" for d in self._docs]), dtype=np.float32)
                        self._llm_vectors = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
                    query_vector = np.asarray(self._embedder.embed_query(query), dtype=np.float32)
                    scores = self._llm_vectors @ (query_vector / max(np.linalg.norm(query_vector), 1e-9))
                except Exception:
                    logger.warning("Embedding unavailable; using local TF-IDF")
                    self._llm_vectors = None
                    self._embedding_failed = True
            if scores is None:
                scores = np.zeros(len(self._docs), dtype=np.float64)
                text = expand_query(query)
                for word, q in self._weights(Counter(tokenize(text))).items():
                    for index, weight in self._postings[word]:
                        scores[index] += weight * q
                for i, doc in enumerate(self._docs):
                    title = normalize(doc["title"])
                    if _matches(normalize(doc["id"]), text):
                        scores[i] += 1.5
                    if section_match(doc, text):
                        scores[i] += 1.4 if doc["reference"]["locator"].startswith(tuple(_SECTION.findall(text))) else 1.0
                    if len(title) >= 2 and title in text:
                        scores[i] += 0.75
                    elif len(text) >= 2 and text in title:
                        scores[i] += 0.16
                    matched = matching_keywords(doc, text)
                    if matched:
                        scores[i] += min(0.45, max(len(k) for k in matched) * 0.055 + len(matched) * 0.025)
                    if doc["source"] == "user" and scores[i] > 0.12:
                        scores[i] *= 1.12
            indices = np.argsort(-scores, kind="stable")[:min(int(top_k), 50)]
            return [{**self._docs[i], 'score': float(scores[i])} for i in indices if scores[i] > 0.05]

    def add_docs(self, items, *, skip_duplicates=False):
        if not isinstance(items, list) or not 1 <= len(items) <= 500:
            raise ValueError("请提供 1–500 条规程的 JSON 数组")
        rows = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("每条规程必须为对象")
            category, title, content = (item.get(k, default) for k, default in
                                        (("category", "其他"), ("title", ""), ("content", "")))
            if not all(isinstance(v, str) and v.strip() for v in (category, title, content)):
                raise ValueError("规程类别、标题和内容不能为空")
            if len(title) > 200 or len(content) > 100_000 or len(category) > 100:
                raise ValueError("规程字段过长")
            origin = item.get("origin", "")
            if not isinstance(origin, str) or len(origin) > 240:
                raise ValueError("来源或版本说明不能超过 240 个字符")
            rows.append((uuid4().hex, category.strip(), title.strip(), content.strip(),
                         "user", datetime.now().isoformat(), json.dumps({"origin": origin.strip()}, ensure_ascii=False)))
        inserted = []
        with self._lock:
            with closing(self._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                for row in rows:
                    if skip_duplicates and conn.execute(
                            "SELECT 1 FROM docs WHERE title=? AND content=? AND source='user'",
                            row[2:4]).fetchone():
                        continue
                    conn.execute("INSERT INTO docs (id,category,title,content,source,created_at,metadata) "
                                 "VALUES (?,?,?,?,?,?,?)", row)
                    inserted.append(row[0])
            self._refresh()
        return inserted

    def add_doc(self, category, title, content):
        return self.add_docs([dict(category=category, title=title, content=content)])[0]

    def delete_doc(self, doc_id):
        with self._lock:
            with closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM docs WHERE id=? AND source='user'", (doc_id,))
            self._refresh()

    def list_docs(self):
        with closing(self._connect()) as conn:
            return [_unpack(row) for row in conn.execute("SELECT * FROM docs ORDER BY created_at DESC, id")]

    def get_stats(self):
        categories, sources = Counter(), Counter()
        with closing(self._connect()) as conn:
            for kind, category, n in conn.execute(
                    "SELECT source,category,count(*) FROM docs GROUP BY source,category"):
                categories[category] += n
                sources[kind] += n
        total = sum(sources.values())
        return {"total": total, "searchable": total - (sources["builtin"] if sources["reference"] else 0),
                "by_category": dict(categories), "by_source": dict(sources)}
