"""A scripted MCP session standing in for Jev: no network, records every request."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from app.agent.jev import JevClient, JevSession


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolResult:
    content: list[Any] = field(default_factory=list)
    structured_content: Any = None
    is_error: bool = False


def text_result(text: str) -> ToolResult:
    return ToolResult(content=[TextBlock(text)])


@dataclass
class FakeJevSession:
    answer: Any = None
    delay: float = 0.0
    error: Exception | None = None
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.requests.append((name, arguments))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.answer


def fake_client(session: FakeJevSession, timeout: float = 1.0) -> JevClient:
    @asynccontextmanager
    async def connect() -> AsyncIterator[JevSession]:
        yield session

    def factory() -> AbstractAsyncContextManager[JevSession]:
        return connect()

    return JevClient(connect=factory, tool="decide", timeout_seconds=timeout)
