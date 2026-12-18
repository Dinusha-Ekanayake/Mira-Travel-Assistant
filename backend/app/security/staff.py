"""Staff authentication and role checks (R7, R8). Permissions are code, not prompts.

Two seeded roles: ``agent`` (enquiries, drafts) and ``approver`` (can also publish).
Passwords come from the environment and are held only as scrypt hashes in memory.
Sessions are signed, expiring tokens in an HttpOnly, SameSite=Strict cookie that also
name a server-side session record (``app.security.sessions``), so signing out ends the
session everywhere. Every state-changing request must carry an ``X-Mira-CSRF`` header (a
cross-site form cannot set it). Failed sign-ins are rate limited per username and per
client IP address.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Literal

from app.security.ratelimit import TokenBucketLimiter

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
    # Keyed fingerprint of the configured password. A session remembers it, so changing
    # the password (and restarting) ends every session made with the old one.
    credential_tag: str = ""

    def check(self, password: str) -> bool:
        candidate = hashlib.scrypt(password.encode("utf-8"), salt=self._salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(candidate, self._hash)

    @property
    def can_publish(self) -> bool:
        return self.role == "approver"


def make_user(
    username: str, role: Role, password: str, *, tag_key: str = "mira-credential-tag"
) -> StaffUser:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    tag = hmac.new(
        tag_key.encode("utf-8"), f"{username}\0{role}\0{password}".encode(), hashlib.sha256
    ).hexdigest()[:32]
    return StaffUser(username, role, salt, digest, tag)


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
    """Failed sign-ins are limited per username and, when known, per client IP address.

    Only failures count, and a successful sign-in clears its username's count, so staff
    who type their password correctly are never slowed down. The username limit stops a
    password guesser who rotates addresses; the address limit stops one address trying
    many usernames.
    """

    def __init__(
        self,
        *,
        user_limit: int = 5,
        user_window: float = 300.0,
        ip_limit: int = 10,
        ip_window: float = 60.0,
        max_keys: int = 10_000,
    ) -> None:
        self.by_user = TokenBucketLimiter(user_limit, user_window, max_keys=max_keys)
        self.by_ip = TokenBucketLimiter(ip_limit, ip_window, max_keys=max_keys)

    def _keys(self, username: str, ip: str | None) -> list[tuple[TokenBucketLimiter, str]]:
        keys = [(self.by_user, username.strip().lower())]
        if ip:
            keys.append((self.by_ip, ip))
        return keys

    def retry_after(self, username: str, ip: str | None, now: float | None = None) -> float:
        """Seconds to wait before another attempt (0 when one is allowed now)."""
        now = time.monotonic() if now is None else now
        return max(limiter.retry_after(key, now) for limiter, key in self._keys(username, ip))

    def failed(self, username: str, ip: str | None, now: float | None = None) -> None:
        for limiter, key in self._keys(username, ip):
            limiter.hit(key, now)

    def succeeded(self, username: str) -> None:
        self.by_user.reset(username.strip().lower())
