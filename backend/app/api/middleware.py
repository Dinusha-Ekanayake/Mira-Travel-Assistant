"""Request middleware (pure ASGI, so the request context survives streaming).

- ``TrustedCallerMiddleware``: the browser never calls the API directly. The Next.js
  server verifies the visitor's signed cookie and forwards the visitor id with
  ``X-Mira-Internal``. When an internal token is configured, every route except health
  checks requires it, and only a caller that presented it is trusted for
  ``X-Mira-Visitor`` and ``X-Mira-Client-Ip``. Without a token (tests, local runs
  without the web tier) no visitor header is trusted and the client address is the TCP
  peer. ``X-Forwarded-For`` is never read: the browser can write it.
- ``RequestLimitsMiddleware``: per-visitor and per-address rate limits on the public
  endpoints that cost money or reach staff (429 with ``Retry-After``), and request
  size caps (413), checked on ``Content-Length`` and on the body actually received.
- ``SecurityHeadersMiddleware``: standard response headers, and ``no-store`` on staff,
  checkout and visitor responses.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.security.context import client_ip, set_client_ip, set_current_owner, verified_owner
from app.security.ratelimit import TokenBucketLimiter, check_all, retry_after_header
from app.security.tokens import owner_ref

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

OPEN_PATHS = {"/health", "/ready"}
_VISITOR = re.compile(r"^v-[A-Za-z0-9_-]{20,64}$")
FIVE_MINUTES, TEN_MINUTES, DAY = 300.0, 600.0, 86_400.0
# Shared rate-limit key for callers identified by neither a visitor nor an address.
ANONYMOUS = "anonymous"


def _headers(scope: Scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}


def _valid_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def token_matches(supplied: str | None, token: str | None) -> bool:
    """Constant-time check of ``X-Mira-Internal`` (False when no token is configured)."""
    if token is None or supplied is None:
        return False
    return hmac.compare_digest(supplied.encode("latin-1"), token.encode("latin-1"))


class TrustedCallerMiddleware:
    def __init__(self, app: ASGIApp, *, internal_token: str | None) -> None:
        self.app = app
        self.token = internal_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        if self.token is not None:
            if not token_matches(headers.get("x-mira-internal", ""), self.token):
                await reject(send, 403, "forbidden")
                return
            visitor = headers.get("x-mira-visitor", "")
            owner = owner_ref(visitor) if _VISITOR.match(visitor) else None
            ip = _valid_ip(headers.get("x-mira-client-ip"))
        else:
            # No token: nobody is trusted to name a visitor. The TCP peer is the client.
            owner = None
            peer = scope.get("client")
            ip = _valid_ip(peer[0]) if peer else None
        set_current_owner(owner)
        set_client_ip(ip)
        try:
            await self.app(scope, receive, send)
        finally:
            set_current_owner(None)
            set_client_ip(None)


@dataclass(frozen=True)
class _Rule:
    limits: tuple[tuple[TokenBucketLimiter, TokenBucketLimiter], ...]  # (per visitor, per ip)
    message: str


class RequestLimitsMiddleware:
    """Rate limits and size caps. Runs inside ``TrustedCallerMiddleware``."""

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        m = settings.rate_limit_ip_multiplier

        def pair(capacity: int, window: float) -> tuple[TokenBucketLimiter, TokenBucketLimiter]:
            return TokenBucketLimiter(capacity, window), TokenBucketLimiter(capacity * m, window)

        self.rules: dict[str, _Rule] = {
            "/agent": _Rule(
                (pair(settings.agent_turns_per_5min, FIVE_MINUTES),
                 pair(settings.agent_turns_per_day, DAY)),
                "Too many messages. Please wait a little before sending another.",
            ),
            "/checkout": _Rule(
                (pair(settings.checkout_attempts_per_10min, TEN_MINUTES),),
                "Too many booking attempts. Please wait a few minutes and try again.",
            ),
            "/visitor/consent": _Rule(
                (pair(settings.consent_changes_per_10min, TEN_MINUTES),),
                "Too many changes. Please wait a few minutes and try again.",
            ),
        }  # fmt: skip

    def _body_cap(self, path: str) -> int:
        if path == "/agent":
            return self.settings.max_body_bytes_agent
        if path.startswith("/staff/studio"):
            return self.settings.max_body_bytes_studio
        return self.settings.max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path", "")).rstrip("/") or "/"
        is_post = scope.get("method") == "POST"
        rule = self.rules.get(path) if is_post else None
        if rule is not None:
            wait = self._spend(rule)
            if wait > 0:
                retry = retry_after_header(wait).encode()
                await reject(send, 429, rule.message, [(b"retry-after", retry)])
                return
        cap = self._body_cap(path)
        declared = _headers(scope).get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > cap):
            await reject(send, 413, "request body too large")
            return
        body = await _read_body(receive, cap)
        if body is None:
            await reject(send, 413, "request body too large")
            return
        if path == "/agent" and is_post:
            problem = self._agent_problem(body)
            if problem is not None:
                await reject(send, *problem)
                return
        await self.app(scope, _replay(body, receive), send)

    def _spend(self, rule: _Rule) -> float:
        """Seconds to wait, or 0 after spending one hit on every applicable limit."""
        owner, ip = verified_owner(), client_ip()
        keys: list[tuple[TokenBucketLimiter, str]] = []
        for per_visitor, per_ip in rule.limits:
            if owner:
                keys.append((per_visitor, owner))
            if ip:
                keys.append((per_ip, ip))
        if not keys:
            # Neither known (no visitor named and no usable address): all such callers
            # share one address-sized allowance, so leaving out the visitor header can
            # never mean unlimited model calls.
            keys = [(per_ip, ANONYMOUS) for _, per_ip in rule.limits]
        return check_all(keys)

    def _agent_problem(self, body: bytes) -> tuple[int, str] | None:
        """Bound the AG-UI run input before the framework parses it in full."""
        try:
            data = json.loads(body)
        except ValueError:
            return None  # the framework answers with its usual 422
        if not isinstance(data, dict):
            return None
        messages = data.get("messages")
        if isinstance(messages, list) and len(messages) > self.settings.agent_max_messages:
            return 413, "conversation too long; please start a new chat"
        thread = data.get("threadId")
        if isinstance(thread, str) and len(thread) > self.settings.agent_max_thread_id_chars:
            return 422, "threadId too long"
        return None


async def _read_body(receive: Receive, cap: int) -> bytes | None:
    """The whole request body, or None as soon as it exceeds ``cap`` bytes."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break  # the client went away; the app sees what arrived
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > cap:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _replay(body: bytes, receive: Receive) -> Receive:
    """Give the app the buffered body once, then the real channel (for disconnects)."""
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


_SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
]
_NO_STORE_PREFIXES = ("/staff", "/checkout", "/visitor", "/ready")


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        no_store = str(scope.get("path", "")).startswith(_NO_STORE_PREFIXES)

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {bytes(k).lower() for k, _ in headers}
                headers += [(k, v) for k, v in _SECURITY_HEADERS if k not in present]
                if no_store:
                    headers = [(k, v) for k, v in headers if bytes(k).lower() != b"cache-control"]
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, with_headers)


async def reject(
    send: Send, status: int, message: str, extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    body = json.dumps({"detail": message}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *(extra or []),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
