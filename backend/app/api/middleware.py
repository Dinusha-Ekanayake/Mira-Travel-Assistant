"""Trusted-caller middleware (pure ASGI, so the request context survives streaming).

The browser never calls the API directly: the Next.js server verifies the visitor's
signed cookie and forwards the visitor id with ``X-Mira-Internal``. When an internal
token is configured, every route except health checks requires it, and only then is
``X-Mira-Visitor`` trusted to identify the owner of quotes and conversations.
"""

from __future__ import annotations

import hmac
import json
import re
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from app.security.context import set_current_owner
from app.security.tokens import owner_ref

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

OPEN_PATHS = {"/health", "/ready"}
_VISITOR = re.compile(r"^v-[A-Za-z0-9_-]{20,64}$")


class TrustedCallerMiddleware:
    def __init__(self, app: ASGIApp, *, internal_token: str | None) -> None:
        self.app = app
        self.token = internal_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if self.token is not None:
            supplied = headers.get("x-mira-internal", "")
            if not hmac.compare_digest(supplied.encode(), self.token.encode()):
                await _reject(send, 403, "forbidden")
                return
        visitor = headers.get("x-mira-visitor", "")
        set_current_owner(owner_ref(visitor) if _VISITOR.match(visitor) else None)
        try:
            await self.app(scope, receive, send)
        finally:
            set_current_owner(None)


async def _reject(send: Send, status: int, message: str) -> None:
    body = json.dumps({"error": message}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
