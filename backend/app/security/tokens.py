"""Signed, expiring tokens (HMAC-SHA256) for staff sessions and visitor ids.

Format: ``<base64url payload>.<base64url signature>``. The payload is JSON. Tokens are
compared in constant time and rejected when expired, malformed or signed with another key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict[str, Any], secret: str, *, ttl_seconds: int) -> str:
    body = {**payload, "exp": int(time.time()) + ttl_seconds}
    raw = _b64(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    mac = hmac.new(secret.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).digest()
    return f"{raw}.{_b64(mac)}"


def verify(token: str | None, secret: str) -> dict[str, Any] | None:
    if not token or token.count(".") != 1 or len(token) > 4096:
        return None
    raw, mac = token.split(".")
    try:
        # A cookie may hold any Latin-1 text: non-ASCII is a malformed token, not a 500.
        expected = hmac.new(secret.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(mac)):
            return None
        payload = json.loads(_unb64(raw))
        expires = int(payload.get("exp", 0)) if isinstance(payload, dict) else 0
    except (ValueError, TypeError, AttributeError):  # UnicodeError and JSON errors included
        return None
    if not isinstance(payload, dict) or expires < int(time.time()):
        return None
    return payload


def derive_key(secret: str, purpose: str) -> str:
    """A separate key per purpose from one configured secret (HMAC-SHA256, hex).

    A token signed for one purpose (say, a staff session) can then never verify as
    another, even though both come from ``MIRA_SESSION_SECRET``.
    """
    return hmac.new(secret.encode("utf-8"), purpose.encode("utf-8"), hashlib.sha256).hexdigest()


def new_visitor_id() -> str:
    return "v-" + secrets.token_urlsafe(24)


def owner_ref(visitor_id: str) -> str:
    """The reference stored with quotes and threads: a one-way hash of the visitor id."""
    return "o-" + hashlib.sha256(visitor_id.encode("utf-8")).hexdigest()[:24]
