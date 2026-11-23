"""Signed tokens, staff passwords, login rate limiting and visitor references."""

from __future__ import annotations

import time

import pytest

from app.security.staff import LoginRateLimiter, StaffDirectory, make_user
from app.security.tokens import new_visitor_id, owner_ref, sign, verify

SECRET = "test-secret-0123456789"


def test_signed_token_round_trip() -> None:
    token = sign({"sub": "agent", "role": "agent"}, SECRET, ttl_seconds=60)
    payload = verify(token, SECRET)
    assert payload is not None
    assert payload["sub"] == "agent"


@pytest.mark.parametrize(
    "tamper",
    [
        lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),
        lambda t: "x" + t,
        lambda t: t.split(".")[0],
        lambda t: "",
    ],
)
def test_tampered_tokens_are_rejected(tamper: object) -> None:
    token = sign({"sub": "agent", "role": "approver"}, SECRET, ttl_seconds=60)
    assert verify(tamper(token), SECRET) is None  # type: ignore[operator]


def test_wrong_key_and_expired_tokens_are_rejected() -> None:
    token = sign({"sub": "agent"}, SECRET, ttl_seconds=60)
    assert verify(token, "another-secret") is None
    expired = sign({"sub": "agent"}, SECRET, ttl_seconds=-1)
    assert verify(expired, SECRET) is None


def test_role_cannot_be_escalated_by_editing_payload() -> None:
    import base64
    import json

    token = sign({"sub": "agent", "role": "agent"}, SECRET, ttl_seconds=60)
    raw, mac = token.split(".")
    forged_body = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    forged_body["role"] = "approver"
    forged_raw = base64.urlsafe_b64encode(json.dumps(forged_body).encode()).rstrip(b"=").decode()
    assert verify(f"{forged_raw}.{mac}", SECRET) is None


def test_staff_passwords() -> None:
    directory = StaffDirectory([make_user("agent", "agent", "correct horse")])
    assert directory.authenticate("agent", "correct horse") is not None
    assert directory.authenticate("agent", "wrong") is None
    assert directory.authenticate("nobody", "correct horse") is None
    approver = make_user("approver", "approver", "pw")
    assert approver.can_publish is True
    assert make_user("a", "agent", "pw").can_publish is False


def test_login_rate_limit() -> None:
    limiter = LoginRateLimiter(limit=3, window=60)
    now = time.monotonic()
    assert all(limiter.allow("1.2.3.4", now) for _ in range(3))
    assert limiter.allow("1.2.3.4", now) is False
    assert limiter.allow("5.6.7.8", now) is True
    assert limiter.allow("1.2.3.4", now + 61) is True


def test_visitor_ids_are_random_and_owner_refs_one_way() -> None:
    a, b = new_visitor_id(), new_visitor_id()
    assert a != b
    assert len(a) > 30
    assert owner_ref(a) == owner_ref(a)
    assert a not in owner_ref(a)
