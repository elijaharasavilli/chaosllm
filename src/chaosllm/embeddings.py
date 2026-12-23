"""Embeddings for RAG apps: OpenAI, Azure and Gemini requests answered with small, repeatable fake vectors.

The fake vector of a text is made from its words, so texts that share words end up close to each other and a
vector search in a test still finds the right document.
"""

from __future__ import annotations

import base64
import hashlib
import math
import re
import struct
from typing import Any

DEFAULT_DIMENSIONS = 1536
GEMINI_DIMENSIONS = 3072


def kind_of(path: str) -> str | None:
    """'openai', 'gemini' or 'gemini_batch' for an embeddings address, else None."""
    if path.endswith("/embeddings"):
        return "openai"
    if path.endswith(":embedContent"):
        return "gemini"
    if path.endswith(":batchEmbedContents"):
        return "gemini_batch"
    return None


def pack(vector: list[float]) -> str:
    return base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode()


def unpack(text: str) -> list[float]:
    raw = base64.b64decode(text)
    return list(struct.unpack(f"<{len(raw) // 4}f", raw))


def fake_vector(text: str, dimensions: int) -> list[float]:
    """One slot per word (by hash), scaled to length 1."""
    vector = [0.0] * dimensions
    for word in re.findall(r"\w+", text.lower()) or ["empty"]:
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % dimensions] += 1.0
    size = math.sqrt(sum(x * x for x in vector))
    return [x / size for x in vector]


def _gemini_text(content: Any) -> str:
    parts = content.get("parts") if isinstance(content, dict) else None
    return " ".join(str(p.get("text") or "") for p in parts or [] if isinstance(p, dict))


def texts_of(kind: str, body: dict[str, Any]) -> list[str]:
    """The texts to embed. OpenAI also takes lists of token numbers; those are used as their own text."""
    if kind == "gemini":
        return [_gemini_text(body.get("content"))]
    if kind == "gemini_batch":
        return [_gemini_text(r.get("content")) for r in body.get("requests") or [] if isinstance(r, dict)]
    given = body.get("input")
    if isinstance(given, list) and given and not isinstance(given[0], int):
        return [x if isinstance(x, str) else str(x) for x in given]
    return [given if isinstance(given, str) else str(given)]


def dimensions_of(kind: str, body: dict[str, Any]) -> int | None:
    """The vector length the app asked for, if it did."""
    if kind == "gemini_batch":
        body = next(iter(body.get("requests") or []), {})
    asked = body.get("dimensions") or body.get("outputDimensionality") or body.get("output_dimensionality")
    return asked if isinstance(asked, int) and asked > 0 else None


def reply(kind: str, body: dict[str, Any], vectors: list[str]) -> dict[str, Any]:
    """The API's own answer around these base64 vectors."""
    if kind == "gemini":
        return {"embedding": {"values": unpack(vectors[0])}}
    if kind == "gemini_batch":
        return {"embeddings": [{"values": unpack(v)} for v in vectors]}
    raw = body.get("encoding_format") == "base64"
    used = sum(len(t) // 4 + 1 for t in texts_of(kind, body))
    return {"object": "list", "model": body.get("model") or "mock-embedding",
            "data": [{"object": "embedding", "index": i, "embedding": v if raw else unpack(v)}
                     for i, v in enumerate(vectors)],
            "usage": {"prompt_tokens": used, "total_tokens": used}}


def vectors_in(kind: str, answer: Any) -> list[str]:
    """The base64 vectors in a real API's answer (to record them)."""
    if not isinstance(answer, dict):
        return []
    if kind == "gemini":
        found = [(answer.get("embedding") or {}).get("values")]
    elif kind == "gemini_batch":
        found = [e.get("values") for e in answer.get("embeddings") or []]
    else:
        found = [d.get("embedding") for d in answer.get("data") or []]
    return [v if isinstance(v, str) else pack(v) for v in found if v]
