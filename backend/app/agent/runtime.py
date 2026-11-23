"""Process-wide services the AG-UI agent needs outside the graph (set once at startup)."""

from __future__ import annotations

from app.visitors.store import InMemoryVisitorStore, VisitorStore

_visitors: VisitorStore = InMemoryVisitorStore()


def configure_visitors(store: VisitorStore) -> None:
    global _visitors
    _visitors = store


def get_visitors() -> VisitorStore:
    return _visitors
