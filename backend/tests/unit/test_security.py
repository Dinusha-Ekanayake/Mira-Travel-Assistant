"""Signed tokens, staff passwords, login rate limiting and visitor references."""

from __future__ import annotations

import time

import pytest

from app.security.ratelimit import TokenBucketLimiter, check_all
from app.security.staff import LoginRateLimiter, StaffDirectory, make_user
from app.security.tokens import derive_key, new_visitor_id, owner_ref, sign, verify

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


def test_token_bucket_rate_limit() -> None:
    limiter = TokenBucketLimiter(3, 60)
    now = time.monotonic()
    assert all(limiter.allow("1.2.3.4", now) for _ in range(3))
    assert limiter.allow("1.2.3.4", now) is False
    assert limiter.retry_after("1.2.3.4", now) == pytest.approx(20)  # one token per 20 s
    assert limiter.allow("5.6.7.8", now) is True
    assert limiter.allow("1.2.3.4", now + 61) is True


def test_login_limits_failures_per_username_and_per_address() -> None:
    limiter = LoginRateLimiter(user_limit=3, user_window=300, ip_limit=5, ip_window=60)
    now = time.monotonic()
    for i in range(3):  # one guesser rotating addresses still hits the username limit
        assert limiter.retry_after("agent", f"10.0.0.{i}", now) == 0
        limiter.failed("agent", f"10.0.0.{i}", now)
    assert limiter.retry_after("Agent ", "10.0.0.9", now) > 0  # names are normalised
    assert limiter.retry_after("approver", "10.0.0.9", now) == 0
    for name in ("a", "b", "c", "d", "e"):  # one address trying many usernames
        limiter.failed(name, "192.0.2.1", now)
    assert limiter.retry_after("approver", "192.0.2.1", now) > 0
    assert limiter.retry_after("approver", None, now) == 0  # unknown address: username only


def test_successful_login_clears_the_username_count() -> None:
    limiter = LoginRateLimiter(user_limit=2, user_window=300)
    limiter.failed("agent", None)
    limiter.succeeded("agent")
    limiter.failed("agent", None)
    assert limiter.retry_after("agent", None) == 0


def test_rate_limiter_memory_is_bounded_and_pruned() -> None:
    limiter = TokenBucketLimiter(2, 10, max_keys=100)
    now = 1000.0
    for i in range(1000):
        limiter.hit(f"k{i}", now + i * 0.001)
    assert len(limiter) <= 100
    limiter.hit("late", now + 100)  # every earlier bucket has refilled: swept on overflow
    for i in range(100):
        limiter.hit(f"n{i}", now + 100)
    assert len(limiter) <= 100


def test_check_all_spends_nothing_when_one_limit_refuses() -> None:
    short, long = TokenBucketLimiter(1, 60), TokenBucketLimiter(5, 60)
    assert check_all([(short, "v"), (long, "v")], 0) == 0
    assert check_all([(short, "v"), (long, "v")], 0) > 0
    assert long.retry_after("v", 0) == 0
    assert long._level("v", 0) == pytest.approx(4)  # the refused request cost nothing


def test_visitor_ids_are_random_and_owner_refs_one_way() -> None:
    a, b = new_visitor_id(), new_visitor_id()
    assert a != b
    assert len(a) > 30
    assert owner_ref(a) == owner_ref(a)
    assert a not in owner_ref(a)


@pytest.mark.parametrize("token", ["\u00e9t\u00e9.abc", "abc.\u00e9", "\u2603.\u2603"])
def test_non_ascii_tokens_are_rejected_not_errors(token: str) -> None:
    assert verify(token, SECRET) is None


def test_signed_payload_with_a_bad_expiry_is_rejected() -> None:
    token = sign({"sub": "agent"}, SECRET, ttl_seconds=60)
    raw, _ = token.split(".")
    import base64
    import hashlib
    import hmac
    import json

    body = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    body["exp"] = "never"
    forged = base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b"=").decode()
    mac = hmac.new(SECRET.encode(), forged.encode(), hashlib.sha256).digest()
    signed = f"{forged}.{base64.urlsafe_b64encode(mac).rstrip(b'=').decode()}"
    assert verify(signed, SECRET) is None


def test_derived_keys_differ_per_purpose() -> None:
    staff = derive_key(SECRET, "staff-session-v1")
    assert staff != derive_key(SECRET, "staff-credential-v1")
    assert staff != SECRET
    token = sign({"sub": "agent"}, staff, ttl_seconds=60)
    assert verify(token, SECRET) is None  # a token for one purpose never verifies as another


def test_password_change_changes_the_credential_tag() -> None:
    old = make_user("agent", "agent", "first password", tag_key="k")
    assert (
        old.credential_tag
        == make_user("agent", "agent", "first password", tag_key="k").credential_tag
    )
    assert (
        old.credential_tag
        != make_user("agent", "agent", "second password", tag_key="k").credential_tag
    )
    assert (
        old.credential_tag
        != make_user("agent", "agent", "first password", tag_key="j").credential_tag
    )
