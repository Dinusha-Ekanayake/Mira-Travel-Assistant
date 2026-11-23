"""Per-request identity, set by trusted middleware and read by graph nodes and services.

The web server verifies the visitor's signed cookie and forwards the visitor id with an
internal token; only then is the visitor trusted. Without a visitor (tests, MCP), the
owner falls back to a hash of the conversation thread.
"""

from __future__ import annotations

from contextvars import ContextVar

from app.security.tokens import owner_ref

_current_owner: ContextVar[str | None] = ContextVar("mira_current_owner", default=None)


def set_current_owner(owner: str | None) -> None:
    _current_owner.set(owner)


def current_owner(thread_id: str | None = None) -> str:
    """Owner reference for this request: the visitor's, else one derived from the thread."""
    owner = _current_owner.get()
    if owner:
        return owner
    return owner_ref(f"thread:{thread_id or 'anonymous'}")
