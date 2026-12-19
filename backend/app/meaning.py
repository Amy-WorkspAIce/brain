"""Search by meaning (AMY-141): one embedding per entry, from the AI Platform's
``POST /v1/embeddings``, so "who designs the site" finds "Sam Lee — designer".

Without an embedding model (the AI Platform answers 404), Brain keeps to word search and asks
again after ``RETRY_SECONDS``. Vectors are float32, stored with the model that made them and a
hash of the text, and remade when either changes.
"""

import hashlib
import logging
import math
import time
from array import array

import httpx

from app.db import Database

log = logging.getLogger(__name__)

RETRY_SECONDS = 600
BATCH = 64
NEAREST = 10
MIN_SCORE = 0.5


def entry_text(e: dict) -> str:
    return f"{e['title']} ({e['kind']}). {e['details']}"[:4000]


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def unpack(blob: bytes) -> array:
    out = array("f")
    out.frombytes(blob)
    return out


def norm(v) -> float:
    return math.sqrt(sum(x * x for x in v)) or 1.0


class Meaning:
    def __init__(self, db: Database, settings, http):
        self.db = db
        self.settings = settings
        self.http = http
        self.off_until = 0.0
        self.model: str | None = None
        self.status: dict = {"model": None, "indexed": 0, "error": None}

    @property
    def on(self) -> bool:
        return bool(self.settings.ai_url and self.settings.ai_key) and time.time() >= self.off_until

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Vectors for ``texts``, or None (no model, or the AI Platform is away)."""
        if not self.on or not texts:
            return None
        try:
            resp = await self.http().post(
                f"{self.settings.ai_url.rstrip('/')}/v1/embeddings",
                json={"model": "auto", "input": texts},
                headers={"Authorization": f"Bearer {self.settings.ai_key}"},
                timeout=60,
            )
        except httpx.HTTPError as exc:
            self.off_until = time.time() + 60
            self.status["error"] = f"The AI Platform couldn't be reached ({exc.__class__.__name__})"
            return None
        if resp.status_code in (404, 405):
            self.off_until = time.time() + RETRY_SECONDS
            self.status["error"] = "No embedding model in the AI Platform; searching by words."
            return None
        if resp.status_code >= 400:
            self.off_until = time.time() + 60
            self.status["error"] = f"Embeddings failed: {resp.status_code}"
            return None
        body = resp.json()
        self.model = str(body.get("model") or "auto")
        self.status |= {"model": self.model, "error": None}
        return [d["embedding"] for d in sorted(body["data"], key=lambda d: d["index"])]

    async def index(self, limit: int = 512) -> int:
        """Embed entries that have no vector, or one for older text or another model."""
        if not self.on:
            return 0
        have = {
            r["entry_id"]: r
            for r in self.db.rows("SELECT entry_id, model, text_hash FROM entry_vectors")
        }
        todo = []
        for e in self.db.rows(
            "SELECT id, kind, title, details FROM entries WHERE status = 'active'"
        ):
            text = entry_text(e)
            v = have.get(e["id"])
            if (
                v is None
                or v["text_hash"] != text_hash(text)
                or (self.model and v["model"] != self.model)
            ):
                todo.append((e["id"], text))
            if len(todo) >= limit:
                break
        done = 0
        for start in range(0, len(todo), BATCH):
            chunk = todo[start : start + BATCH]
            vectors = await self.embed([t for _, t in chunk])
            if vectors is None or len(vectors) != len(chunk):
                break
            for (entry_id, text), vec in zip(chunk, vectors, strict=True):
                self.db.run(
                    "INSERT INTO entry_vectors (entry_id, model, text_hash, vector) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT(entry_id) DO UPDATE SET "
                    "model = excluded.model, "
                    "text_hash = excluded.text_hash, vector = excluded.vector",
                    (entry_id, self.model or "auto", text_hash(text), pack(vec)),
                )
                done += 1
        self.status["indexed"] = self.db.one("SELECT COUNT(*) AS n FROM entry_vectors")["n"]
        return done

    async def nearest(self, query: str, k: int = NEAREST) -> list[str]:
        """Entry ids closest in meaning to ``query``, best first (callers filter what the
        person may see). Empty without an embedding model."""
        if not query.strip() or not self.on:
            return []
        if not self.db.one("SELECT 1 FROM entry_vectors LIMIT 1"):
            return []
        vectors = await self.embed([query[:4000]])
        if not vectors:
            return []
        q = vectors[0]
        qn = norm(q)
        scored = []
        for r in self.db.rows("SELECT entry_id, model, vector FROM entry_vectors"):
            if self.model and r["model"] != self.model:
                continue
            v = unpack(r["vector"])
            if len(v) != len(q):
                continue
            score = sum(a * b for a, b in zip(q, v, strict=True)) / (qn * norm(v))
            if score >= MIN_SCORE:
                scored.append((score, r["entry_id"]))
        scored.sort(reverse=True)
        return [entry_id for _, entry_id in scored[:k]]
