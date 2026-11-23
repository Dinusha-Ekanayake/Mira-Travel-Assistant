"""Staff authentication and role checks (R7, R8). Permissions are code, not prompts.

Two seeded roles: ``agent`` (enquiries, drafts) and ``approver`` (can also publish).
Passwords come from the environment and are held only as scrypt hashes in memory.
Sessions are signed, expiring tokens in an HttpOnly, SameSite=Strict cookie, and every
state-changing request must carry an ``X-Mira-CSRF`` header (a cross-site form cannot
set it). Login attempts are rate limited per client.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Literal

Role = Literal["agent", "approver"]
SESSION_COOKIE = "mira_staff"
CSRF_HEADER = "x-mira-csrf"
SESSION_TTL_SECONDS = 8 * 3600


@dataclass(frozen=True)
class StaffUser:
    username: str
    role: Role
    _salt: bytes
    _hash: bytes

    def check(self, password: str) -> bool:
        candidate = hashlib.scrypt(password.encode("utf-8"), salt=self._salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(candidate, self._hash)

    @property
    def can_publish(self) -> bool:
        return self.role == "approver"


def make_user(username: str, role: Role, password: str) -> StaffUser:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return StaffUser(username, role, salt, digest)


class StaffDirectory:
    def __init__(self, users: list[StaffUser]) -> None:
        self._users = {u.username: u for u in users}
        # Constant-ish time for unknown users: always run one scrypt check.
        self._dummy = make_user("_", "agent", secrets.token_urlsafe(16))

    def authenticate(self, username: str, password: str) -> StaffUser | None:
        user = self._users.get(username)
        if user is None:
            self._dummy.check(password)
            return None
        return user if user.check(password) else None

    def get(self, username: str) -> StaffUser | None:
        return self._users.get(username)

    @property
    def configured(self) -> bool:
        return bool(self._users)


class LoginRateLimiter:
    """At most ``limit`` attempts per ``window`` seconds per client key."""

    def __init__(self, limit: int = 5, window: float = 60.0) -> None:
        self.limit = limit
        self.window = window
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        attempts = self._attempts[key]
        while attempts and now - attempts[0] > self.window:
            attempts.popleft()
        if len(attempts) >= self.limit:
            return False
        attempts.append(now)
        return True
