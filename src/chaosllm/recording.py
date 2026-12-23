"""Record one real run of an app, then answer from that recording: real conversations, no key, no cost.

A recording is one JSON file with the AI answers, the embeddings and the web tool replies of one healthy run.
Under chaos an app does not send exactly the same requests again (it retries, switches model, tells the model
about a broken tool call), so a request without an exact match gets the closest recorded answer: the last
recorded step whose conversation is already contained in the new one.

API keys are never written: request headers are not stored, and key-like values in addresses and texts are
replaced with "[removed]".
"""

from __future__ import annotations

import base64
import copy
import json
import re
import threading
import time
import uuid
from collections import Counter
from typing import Any
from urllib.parse import parse_qsl, urlencode

from ._version import __version__

FORMAT_VERSION = 1
REMOVED = "[removed]"

_KEYLIKE = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{30,}|gsk_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}|hf_[A-Za-z0-9]{25,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
_KEY_PARAM = re.compile(r"key|token|secret|passw|signature|^sig$|appid|app_id|^auth", re.I)


class RecordingError(ValueError):
    """The file is not a ChaosLLM recording, or can't be read."""


def clean(text: str) -> str:
    """The text without anything that looks like an API key."""
    return _KEYLIKE.sub(REMOVED, text)


def clean_query(query: str) -> str:
    """The query string without the values of key-like parameters (?appid=..., ?api_key=...)."""
    if not query:
        return ""
    return urlencode([(k, REMOVED if _KEY_PARAM.search(k) else clean(v))
                      for k, v in parse_qsl(query, keep_blank_values=True)])


def clean_body(raw: bytes) -> str:
    """A request body as text without keys. JSON is written the same way each time, so it can be compared."""
    text = raw.decode("utf-8", errors="replace")
    try:
        text = json.dumps(_clean_json(json.loads(text)), sort_keys=True, ensure_ascii=False)
    except ValueError:
        pass
    return clean(text)


def _clean_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: REMOVED if isinstance(v, str) and re.search(r"api_?key|token$|secret|password", str(k), re.I)
                else _clean_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_json(v) for v in value]
    return value


# --------------------------------------------------------------------------- comparing conversations


def _text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return clean(content)
    if isinstance(content, list) and all(isinstance(p, dict) and p.get("type") in ("text", "input_text")
                                         for p in content):
        return clean(" ".join(str(p.get("text") or "") for p in content))
    return clean(json.dumps(content, sort_keys=True, ensure_ascii=False))


def _call(call: dict[str, Any]) -> tuple[str, str]:
    fn = call.get("function") or {}
    raw = str(fn.get("arguments") or "")
    try:
        raw = json.dumps(json.loads(raw or "{}"), sort_keys=True)
    except ValueError:
        pass
    return str(fn.get("name")), clean(raw)


def signatures(messages: list[dict[str, Any]]) -> tuple[list[tuple], list[tuple]]:
    """(loose, exact) signature of each message. Loose ignores what a tool answered, because a live tool can
    answer differently each time; both ignore call ids, which are random."""
    loose: list[tuple] = []
    exact: list[tuple] = []
    calls: dict[str, tuple[str, str]] = {}
    for m in messages:
        role = str(m.get("role"))
        if role == "tool":
            ref = str(m.get("tool_call_id"))
            called = calls.get(ref) or next((c for c in reversed(calls.values()) if c[0] == ref), ("", ""))
            loose.append(("tool", called))
            exact.append(("tool", called, _text(m.get("content"))))
            continue
        made = tuple(_call(c) for c in m.get("tool_calls") or [])
        for c, sig in zip(m.get("tool_calls") or [], made, strict=True):
            calls[str(c.get("id"))] = sig
        sig = ("system" if role == "developer" else role, _text(m.get("content")).strip(), made)
        loose.append(sig)
        exact.append(sig)
    return loose, exact


def _fresh_ids(answer: dict[str, Any]) -> dict[str, Any]:
    """The same answer with new tool call ids, because it can be given twice in one conversation."""
    out = copy.deepcopy(answer)
    for choice in out.get("choices") or []:
        for call in (choice.get("message") or {}).get("tool_calls") or []:
            call["id"] = f"call_{uuid.uuid4().hex[:12]}"
    return out


# --------------------------------------------------------------------------- the recording


class Recording:
    """AI answers, embeddings and web tool replies of one run. Safe to use from several threads."""

    def __init__(self) -> None:
        self.llm: list[dict[str, Any]] = []
        self.embeddings: list[dict[str, Any]] = []
        self.http: list[dict[str, Any]] = []
        self.tools: dict[str, dict[str, str]] = {}  # name -> {"kind": "tool" | "search", "path": "/v1"}
        self.command = ""
        self.recorded_at = time.strftime("%Y-%m-%d")
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ writing
    def add_llm(self, api: str, chat_body: dict[str, Any], answer: dict[str, Any]) -> None:
        messages = json.loads(clean(json.dumps(chat_body.get("messages") or [], ensure_ascii=False)))
        with self._lock:
            self.llm.append({"api": api, "model": chat_body.get("model"), "messages": messages,
                             "answer": json.loads(clean(json.dumps(answer, ensure_ascii=False)))})

    def add_embedding(self, texts: list[str], vectors: list[str]) -> None:
        """Vectors are base64 float32, as the OpenAI API sends them."""
        with self._lock:
            for t, v in zip(texts, vectors, strict=False):
                self.embeddings.append({"text": clean(t), "vector": v})

    def add_http(self, tool: str, method: str, path: str, query: str, body: bytes, status: int, ctype: str,
                 reply: bytes) -> None:
        entry: dict[str, Any] = {"tool": tool, "method": method, "path": clean(path), "query": clean_query(query),
                                 "body": clean_body(body), "status": status, "type": ctype}
        try:
            entry["reply"] = clean(reply.decode("utf-8"))
        except UnicodeDecodeError:
            entry["reply_base64"] = base64.b64encode(reply).decode()
        with self._lock:
            self.http.append(entry)

    def to_dict(self) -> dict[str, Any]:
        return {"chaosllm_recording": FORMAT_VERSION, "made_with": __version__, "recorded_at": self.recorded_at,
                "command": clean(self.command), "tools": self.tools, "llm": self.llm,
                "embeddings": self.embeddings, "http": self.http}

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.to_dict(), f, indent=1, ensure_ascii=False)
            f.write("\n")

    @classmethod
    def load(cls, path: str) -> Recording:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except OSError as e:
            raise RecordingError(f"could not read the recording {path}: {e.strerror or e}") from None
        except ValueError:
            raise RecordingError(f"{path} is not valid JSON") from None
        version = data.get("chaosllm_recording") if isinstance(data, dict) else None
        if version is None:
            raise RecordingError(f"{path} is not a ChaosLLM recording (make one with 'chaosllm record')")
        if version != FORMAT_VERSION:
            raise RecordingError(f"{path} was made by a newer ChaosLLM; update with: pip install -U chaosllm")
        rec = cls()
        rec.llm, rec.embeddings, rec.http = data.get("llm") or [], data.get("embeddings") or [], data.get("http") or []
        rec.tools, rec.command = data.get("tools") or {}, data.get("command") or ""
        rec.recorded_at = data.get("recorded_at") or ""
        return rec


class Player:
    """Answers one run from a recording and counts how well each answer fitted."""

    def __init__(self, rec: Recording):
        self.rec = rec
        self.exact = self.closest = self.missing = 0
        self._served: Counter[Any] = Counter()
        self._lock = threading.Lock()
        self._sigs = [signatures(e.get("messages") or []) for e in rec.llm]
        self._vectors = {e["text"]: e["vector"] for e in rec.embeddings}

    def _count(self, how: str) -> None:
        with self._lock:
            setattr(self, how, getattr(self, how) + 1)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"exact": self.exact, "closest": self.closest, "missing": self.missing}

    def _nth(self, key: Any, options: list[int]) -> int:
        """The same request recorded several times is answered in the recorded order, then with the last one."""
        with self._lock:
            i = min(self._served[key], len(options) - 1)
            self._served[key] += 1
        return options[i]

    # ------------------------------------------------------------------ AI answers
    def answer(self, chat_body: dict[str, Any]) -> dict[str, Any] | None:
        """The recorded answer for this conversation, or None if the recording has no AI answers at all."""
        if not self.rec.llm:
            self._count("missing")
            return None
        loose, exact = signatures(chat_body.get("messages") or [])
        same = [i for i, (_, e) in enumerate(self._sigs) if e == exact]
        if same:
            self._count("exact")
            return _fresh_ids(self.rec.llm[self._nth(tuple(exact), same)]["answer"])
        self._count("closest")
        want_loose, want_exact = Counter(loose), Counter(exact)

        def fit(i: int) -> tuple:
            have, have_exact = self._sigs[i]
            shared = sum((Counter(have) & want_loose).values())
            contained = shared == len(have)
            return (contained, len(have) if contained else shared / max(1, len(have)),
                    sum((Counter(have_exact) & want_exact).values()), -abs(len(have) - len(loose)), -i)

        return _fresh_ids(self.rec.llm[max(range(len(self._sigs)), key=fit)]["answer"])

    # ------------------------------------------------------------------ embeddings
    def vector(self, text: str) -> str | None:
        found = self._vectors.get(clean(text))
        self._count("exact" if found is not None else "missing")
        return found

    @property
    def dimensions(self) -> int | None:
        """Length of the recorded vectors (4 bytes a number)."""
        for v in self._vectors.values():
            return len(base64.b64decode(v)) // 4
        return None

    # ------------------------------------------------------------------ web tools
    def reply(self, tool: str, method: str, path: str, query: str, body: bytes) -> tuple[int, str, bytes] | None:
        """(status, content type, body) for one web tool call, or None if the tool was never called like this."""
        path, query, sent = clean(path), clean_query(query), clean_body(body)
        mine = [i for i, e in enumerate(self.rec.http) if e["tool"] == tool and e["method"] == method]
        for how, options in (
            ("exact", [i for i in mine if self._same(i, path, query, sent)]),
            ("closest", [i for i in mine if self.rec.http[i]["path"] == path]),
        ):
            if options:
                self._count(how)
                e = self.rec.http[self._nth((tool, method, path, query, sent), options)]
                raw = base64.b64decode(e["reply_base64"]) if "reply_base64" in e else e["reply"].encode()
                return int(e["status"]), str(e["type"]), raw
        self._count("missing")
        return None

    def _same(self, i: int, path: str, query: str, sent: str) -> bool:
        e = self.rec.http[i]
        return e["path"] == path and e["query"] == query and e["body"] == sent
