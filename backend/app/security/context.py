"""Per-request identity, set by trusted middleware and read by routes, nodes and services.

The web server verifies the visitor's signed cookie and forwards the visitor id with an
internal token; only then is the visitor trusted. Without a verified visitor (tests,
MCP, local runs without the web tier) the agent falls back to a hash of the conversation
thread, while visitor-scoped REST routes refuse the request (``verified_owner``).
"""

from __future__ import annotations

from contextvars import ContextVar

from app.security.tokens import owner_ref

_current_owner: ContextVar[str | None] = ContextVar("mira_current_owner", default=None)
_client_ip: ContextVar[str | None] = ContextVar("mira_client_ip", default=None)


def set_current_owner(owner: str | None) -> None:
    _current_owner.set(owner)


def set_client_ip(ip: str | None) -> None:
    _client_ip.set(ip)


def verified_owner() -> str | None:
    """The verified visitor's owner reference, or None when no visitor was verified."""
    return _current_owner.get()


def client_ip() -> str | None:
    """The caller's IP address, only when it is known and comes from a trusted source."""
    return _client_ip.get()


def current_owner(thread_id: str | None = None) -> str:
    """Owner reference for this request: the visitor's, else one derived from the thread."""
    owner = _current_owner.get()
    if owner:
        return owner
    return owner_ref(f"thread:{thread_id or 'anonymous'}")
