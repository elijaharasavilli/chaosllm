"""One shared HTTP client for everything ChaosLLM forwards.

A new client for every call reads the certificates from disk again and makes a new TLS connection. On a slow laptop that
costs more than the answer itself, and it was counted as if the AI were slow. The shared client keeps connections open.
"""

from __future__ import annotations

import threading
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

_lock = threading.Lock()
_client: httpx.Client | None = None


def client() -> httpx.Client:
    """The client of this process. Safe to use from many threads."""
    global _client
    with _lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(
                timeout=120.0,
                # Every call stands alone: a cookie of one reply must never travel with the next request.
                cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
                # Forget a quiet connection before the usual server does (Node closes after 5 s), or a request can meet
                # a connection that is just being closed.
                limits=httpx.Limits(max_connections=None, max_keepalive_connections=20, keepalive_expiry=4.0))
        return _client
