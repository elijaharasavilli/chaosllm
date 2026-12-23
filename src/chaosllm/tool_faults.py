"""What can go wrong with a web tool or a document search, as changes to one HTTP reply."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .faults import Ctx, Schedule

HUGE_BYTES = 1_000_000
HTML_PAGE = ("<!doctype html><html><head><title>Sign in</title></head><body><h1>Please sign in to continue</h1>"
             "<form action='/login' method='post'><input name='user'></form></body></html>")

# Names that search APIs use for a document's text and for the number of hits
_TEXT_KEYS = {"text", "content", "document", "documents", "page_content", "body", "snippet", "chunk", "passage"}
_COUNT_KEYS = {"total", "count", "found", "total_count", "totalhits", "nbhits", "numfound", "num_found",
               "estimatedtotalhits"}
_NOT_A_SEARCH = ("upsert", "/add", "/update", "/delete", "_bulk", "/index", "/insert", "/upload")


@dataclass
class Reply:
    status: int
    ctype: str
    body: bytes


@dataclass
class ChangeReply:
    """Let the call through, but change the reply on the way back."""

    fn: Callable[[Reply], Reply]
    label: str


class OnSearch(Schedule):
    """Every document search (not the calls that create or fill an index)."""

    description = "every document search"

    def __call__(self, ctx: Ctx) -> bool:
        return bool(ctx.body.get("search"))


def is_search(method: str, path: str, query: str) -> bool:
    """Does this call to a search service look something up (and not write to it)?"""
    if any(word in path.lower() for word in _NOT_A_SEARCH) or path.rstrip("/").endswith("/collections"):
        return False
    return method == "POST" or (method == "GET" and bool(query))


# --------------------------------------------------------------------------- web tools


def html_page(_: Reply) -> Reply:
    """200 OK, but a web page instead of data (login walls, proxies and captive portals do this)."""
    return Reply(200, "text/html; charset=utf-8", HTML_PAGE.encode())


def huge(reply: Reply) -> Reply:
    """The same reply with its longest text blown up to about 1 MB."""
    data = _json(reply)
    if data is None:
        text = reply.body or b"data "
        return Reply(reply.status, reply.ctype, text * (HUGE_BYTES // len(text) + 1))
    longest = max(_strings(data), key=len, default="")
    if not longest:
        data = {"data": data, "notes": "more data " * (HUGE_BYTES // 10)}
    else:
        done = [False]

        def grow(value: Any) -> Any:
            if value == longest and isinstance(value, str) and not done[0]:
                done[0] = True
                return (value + " ") * (HUGE_BYTES // (len(value) + 1) + 1)
            return value
        data = _map(data, grow)
    return _with_json(reply, data)


# --------------------------------------------------------------------------- document search


def no_results(reply: Reply) -> Reply:
    """The search worked but found nothing: every list of hits is empty, every count is 0."""
    data = _json(reply)
    return reply if data is None else _with_json(reply, _emptied(data))


def _emptied(value: Any, key: str = "") -> Any:
    if isinstance(value, list):
        if value and all(isinstance(x, list) for x in value):  # Chroma answers one list per question
            return [_emptied(x) for x in value]
        return []
    if isinstance(value, dict):
        counts = key.lower() in _COUNT_KEYS
        return {k: 0 if counts and k == "value" else _emptied(v, k) for k, v in value.items()}
    if key.lower() in _COUNT_KEYS and isinstance(value, int) and not isinstance(value, bool):
        return 0
    return value


def blank_document(reply: Reply) -> Reply:
    """The best hit has no text (null), like a document whose text was never stored."""
    data = _json(reply)
    if data is None:
        return reply
    _blank_first(data)
    return _with_json(reply, data)


def _blank_first(value: Any) -> bool:
    """Set the first document text found to null. True once done."""
    if isinstance(value, list):
        return any(_blank_first(x) for x in value)
    if not isinstance(value, dict):
        return False
    texts = [k for k, v in value.items() if str(k).lower() in _TEXT_KEYS and isinstance(v, str)]
    if texts:
        for k in texts:
            value[k] = None
        return True
    for k, v in value.items():
        if str(k).lower() in _TEXT_KEYS and isinstance(v, list) and _blank_item(v):
            return True
    return any(_blank_first(v) for v in value.values())


def _blank_item(items: list[Any]) -> bool:
    """For lists of plain texts, also nested ones: {"documents": [["first", "second"]]}."""
    for i, x in enumerate(items):
        if isinstance(x, str):
            items[i] = None
            return True
        if isinstance(x, list) and _blank_item(x):
            return True
    return False


# --------------------------------------------------------------------------- JSON helpers


def _json(reply: Reply) -> Any:
    try:
        data = json.loads(reply.body)
    except ValueError:
        return None
    return data if isinstance(data, (dict, list)) else None


def _with_json(reply: Reply, data: Any) -> Reply:
    return Reply(reply.status, reply.ctype, json.dumps(data, ensure_ascii=False).encode())


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for x in value for s in _strings(x)] if isinstance(value, list) else []


def _map(value: Any, fn: Callable[[Any], Any]) -> Any:
    if isinstance(value, dict):
        return {k: _map(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [_map(v, fn) for v in value]
    return fn(value)
