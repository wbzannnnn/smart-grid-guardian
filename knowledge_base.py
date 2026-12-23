"""SQLite-backed RAG with a shared document/query TF-IDF vocabulary.

Indexes are derived in memory from SQLite; no pickle or stale on-disk vectors.
Each operation reads a database snapshot so other sessions' edits are visible.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
import logging
import re
import sqlite3
import threading
from uuid import uuid4

import numpy as np

logger = logging.getLogger(__name__)


def tokenize(text):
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
            existed = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs'").fetchone()
            conn.execute("""CREATE TABLE IF NOT EXISTS docs (
                id TEXT PRIMARY KEY, category TEXT, title TEXT, content TEXT,
                source TEXT DEFAULT 'builtin', created_at TEXT)""")
            conn.execute("""UPDATE docs SET content=replace(content,'隔achen关','隔离开关')
                            WHERE id='r010' AND source='builtin' AND instr(content,'隔achen关')>0""")
            if not existed:
                conn.executemany("INSERT OR IGNORE INTO docs VALUES (?, ?, ?, ?, 'builtin', ?)",
                                 [(d['id'], d['category'], d['title'], d['content'], datetime.now().isoformat())
                                  for d in builtin_docs])
        self._refresh()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _refresh(self):
        with closing(self._connect()) as conn:
            docs = [dict(row) for row in conn.execute("SELECT * FROM docs ORDER BY id")]
        signature = tuple((d['id'], d['category'], d['title'], d['content']) for d in docs)
        if signature == self._signature:
            return
        self._docs = docs
        self._llm_vectors = None
        self._embedding_failed = False
        counts = [Counter(tokenize(f"{d['title']} {d['title']} {d['content']}")) for d in docs]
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
        weights = {w: (1 + np.log(c)) * self._idf[w] for w, c in counter.items() if w in self._idf}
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
                for word, q in self._weights(Counter(tokenize(query))).items():
                    for index, weight in self._postings[word]:
                        scores[index] += weight * q
                # An exact title match should survive normalization even in a long article.
                for index, doc in enumerate(self._docs):
                    title = doc["title"].strip().casefold()
                    if len(title) >= 2 and title in query.casefold():
                        scores[index] = max(scores[index], 0.95)
            indices = np.argsort(-scores, kind="stable")[:min(int(top_k), 50)]
            return [{**self._docs[i], 'score': float(scores[i])} for i in indices if scores[i] > 0.05]

    def add_docs(self, items):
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
            rows.append((uuid4().hex, category.strip(), title.strip(), content.strip(),
                         "user", datetime.now().isoformat()))
        with self._lock:
            with closing(self._connect()) as conn, conn:
                conn.executemany("INSERT INTO docs VALUES (?, ?, ?, ?, ?, ?)", rows)
            self._refresh()
        return [row[0] for row in rows]

    def add_doc(self, category, title, content):
        return self.add_docs([dict(category=category, title=title, content=content)])[0]

    def delete_doc(self, doc_id):
        with self._lock:
            with closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM docs WHERE id=? AND source='user'", (doc_id,))
            self._refresh()

    def list_docs(self):
        with closing(self._connect()) as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM docs ORDER BY created_at DESC, id")]

    def get_stats(self):
        docs = self.list_docs()
        return {'total': len(docs), 'by_category': dict(Counter(d['category'] for d in docs)),
                'by_source': dict(Counter(d['source'] for d in docs))}
