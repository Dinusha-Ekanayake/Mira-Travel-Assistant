"""API hardening: trusted headers, sign-in limits, sessions, rate and size limits, 422
privacy, security headers and readiness."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.router import Intent
from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.config import Settings
from app.security.tokens import sign
from tests.integration.test_api_security import QUICK, SCRIPT, TOKEN, _cards, _run, _visitor
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "today": date(2026, 11, 19),
        "tracing_enabled": False,
        "internal_token": SecretStr(TOKEN),
        "session_secret": SecretStr("s" * 40),
        "agent_password": SecretStr("agent-pass"),
        "approver_password": SecretStr("approver-pass"),
        "login_failure_delay_seconds": 0,
    }
    return Settings(**{**base, **overrides})


def _client(**overrides: Any) -> TestClient:
    llm = FakeLLM({"router": lambda text: SCRIPT.get(text, router_output(Intent.UNCLEAR))})
    return TestClient(create_app(_settings(**overrides), llm=llm, store=InMemoryQuoteStore()))


@pytest.fixture
def client() -> TestClient:
    return _client()


def _h(visitor: str | None = None, ip: str | None = None, **extra: str) -> dict[str, str]:
    headers = {"X-Mira-Internal": TOKEN, **extra}
    if visitor:
        headers["X-Mira-Visitor"] = visitor
    if ip:
        headers["X-Mira-Client-Ip"] = ip
    return headers


def _login(client: TestClient, user: str, password: str, **headers: str) -> Any:
    return client.post(
        "/staff/login",
        json={"username": user, "password": password},
        headers={**_h(**headers), "X-Mira-CSRF": "1"},
    )


def _checkout_body(quote_id: str = "Q-AAAAAAAAAA", **overrides: Any) -> dict[str, Any]:
    return {
        "quote_id": quote_id,
        "method": "test-approve",
        "idempotency_key": uuid.uuid4().hex,
        "contact": {"name": "Ada Traveller", "email": "ada@example.org"},
        **overrides,
    }


# Trusted headers ------------------------------------------------------------------------


def test_visitor_routes_refuse_requests_without_a_verified_visitor(client: TestClient) -> None:
    assert client.post("/visitor/consent", json={"consent": True}, headers=_h()).status_code == 401
    assert client.get("/visitor/consent", headers=_h()).status_code == 401
    assert client.post("/checkout", json=_checkout_body(), headers=_h()).status_code == 401
    bad_id = _h(visitor="not-a-visitor-id")
    assert (
        client.post("/visitor/consent", json={"consent": True}, headers=bad_id).status_code == 401
    )


def test_without_an_internal_token_no_visitor_header_is_trusted() -> None:
    client = _client(internal_token=None)
    forged = {"X-Mira-Visitor": _visitor()}
    assert (
        client.post("/visitor/consent", json={"consent": True}, headers=forged).status_code == 401
    )
    assert client.post("/checkout", json=_checkout_body(), headers=forged).status_code == 401


def test_x_forwarded_for_never_resets_the_sign_in_limit(client: TestClient) -> None:
    codes = [
        _login(client, "agent", "wrong", **{"X-Forwarded-For": f"203.0.113.{i}"}).status_code
        for i in range(7)
    ]
    assert codes[:5] == [401] * 5
    assert codes[5:] == [429, 429]
    limited = _login(client, "agent", "agent-pass", ip="198.51.100.7")
    assert limited.status_code == 429  # the username is locked whatever the address
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.json()["detail"]
    assert _login(client, "approver", "approver-pass").status_code == 200  # others unaffected


def test_one_client_address_cannot_try_many_usernames(client: TestClient) -> None:
    ip = "198.51.100.20"
    codes = [_login(client, f"user{i}", "guess", ip=ip).status_code for i in range(11)]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429
    # The same address header from an untrusted caller is ignored (403 before anything).
    untrusted = client.post(
        "/staff/login",
        json={"username": "agent", "password": "agent-pass"},
        headers={"X-Mira-Internal": "wrong", "X-Mira-Client-Ip": ip, "X-Mira-CSRF": "1"},
    )
    assert untrusted.status_code == 403
    assert _login(client, "agent", "agent-pass", ip="198.51.100.21").status_code == 200


def test_a_successful_sign_in_resets_the_username_count(client: TestClient) -> None:
    for _ in range(4):
        assert _login(client, "agent", "wrong").status_code == 401
    assert _login(client, "agent", "agent-pass").status_code == 200
    assert [_login(client, "agent", "wrong").status_code for _ in range(4)] == [401] * 4


# Sessions -------------------------------------------------------------------------------


def test_non_ascii_staff_cookie_is_a_401_not_a_500(client: TestClient) -> None:
    raw = "mira_staff=été.abc".encode("latin-1")
    response = client.get("/staff/me", headers={"X-Mira-Internal": TOKEN, "Cookie": raw})  # type: ignore[dict-item]
    assert response.status_code == 401


def test_sign_out_ends_the_session_for_every_copy_of_the_cookie(client: TestClient) -> None:
    assert _login(client, "agent", "agent-pass").status_code == 200
    copied = client.cookies.get("mira_staff")
    assert copied
    thief = TestClient(client.app)
    thief.cookies.set("mira_staff", copied)
    assert thief.get("/staff/me", headers=_h()).status_code == 200
    out = client.post("/staff/logout", headers={**_h(), "X-Mira-CSRF": "1"})
    assert out.status_code == 204
    assert thief.get("/staff/me", headers=_h()).status_code == 401
    assert client.get("/staff/me", headers=_h()).status_code == 401


def test_a_password_change_ends_existing_sessions(client: TestClient) -> None:
    assert _login(client, "agent", "agent-pass").status_code == 200
    cookie = client.cookies.get("mira_staff")
    assert cookie
    restarted = _client(agent_password=SecretStr("a-new-agent-password"))
    restarted.app.state.staff_sessions = client.app.state.staff_sessions  # type: ignore[attr-defined]
    restarted.cookies.set("mira_staff", cookie)
    assert restarted.get("/staff/me", headers=_h()).status_code == 401
    same = _client()  # same password after a restart: the session survives
    same.app.state.staff_sessions = client.app.state.staff_sessions  # type: ignore[attr-defined]
    same.cookies.set("mira_staff", cookie)
    assert same.get("/staff/me", headers=_h()).status_code == 200


def test_a_cookie_signed_with_the_raw_secret_is_refused(client: TestClient) -> None:
    # Staff sessions use a key derived from MIRA_SESSION_SECRET, not the secret itself.
    forged = sign({"sub": "approver", "role": "approver"}, "s" * 40, ttl_seconds=600)
    client.cookies.set("mira_staff", forged)
    assert client.get("/staff/me", headers=_h()).status_code == 401


# Input validation -----------------------------------------------------------------------


def test_whitespace_only_notes_are_rejected_before_the_database(client: TestClient) -> None:
    _run(client, f"t-{uuid.uuid4().hex}", QUICK, _visitor())
    assert _login(client, "agent", "agent-pass").status_code == 200
    enquiry = client.get("/staff/enquiries", headers=_h()).json()[0]
    path = f"/staff/enquiries/{enquiry['enquiry_id']}/notes"
    blank = client.post(path, json={"body": "   \n\t "}, headers={**_h(), "X-Mira-CSRF": "1"})
    assert blank.status_code == 422
    padded = client.post(path, json={"body": "  Called  "}, headers={**_h(), "X-Mira-CSRF": "1"})
    assert padded.json()["notes"][-1]["body"] == "Called"
    assert client.get("/staff/enquiries?limit=0", headers=_h()).status_code == 422


def test_validation_errors_do_not_echo_personal_data(client: TestClient) -> None:
    body = _checkout_body(contact={"name": "Ada Lovelace-Private", "email": "ada-secret@nowhere"})
    response = client.post("/checkout", json=body, headers=_h(_visitor()))
    assert response.status_code == 422
    text = response.text
    assert "Ada Lovelace-Private" not in text
    assert "ada-secret" not in text
    detail = response.json()["detail"]
    assert detail
    assert set(detail[0]) == {"type", "loc", "msg"}
    assert ["body", "contact", "email"] in [d["loc"] for d in detail]


# Rate limits ----------------------------------------------------------------------------


def test_agent_turns_are_rate_limited_per_visitor() -> None:
    client = _client(agent_turns_per_5min=2)
    visitor = _visitor()
    for _ in range(2):
        assert client.post("/agent", json={}, headers=_h(visitor)).status_code == 422
    limited = client.post("/agent", json={}, headers=_h(visitor))
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    assert "detail" in limited.json()
    assert client.post("/agent", json={}, headers=_h(_visitor())).status_code == 422


def test_agent_turns_are_rate_limited_per_client_address() -> None:
    client = _client(agent_turns_per_5min=1, rate_limit_ip_multiplier=2)
    ip = "192.0.2.50"
    codes = [
        client.post("/agent", json={}, headers=_h(_visitor(), ip)).status_code for _ in range(3)
    ]
    assert codes == [422, 422, 429]  # fresh visitor ids do not escape the address limit
    assert client.post("/agent", json={}, headers=_h(_visitor(), "192.0.2.51")).status_code == 422


def test_daily_agent_limit_applies_too() -> None:
    client = _client(agent_turns_per_5min=50, agent_turns_per_day=3)
    visitor = _visitor()
    codes = [client.post("/agent", json={}, headers=_h(visitor)).status_code for _ in range(4)]
    assert codes == [422, 422, 422, 429]


def test_checkout_attempts_are_rate_limited_so_staff_cannot_be_flooded() -> None:
    client = _client(checkout_attempts_per_10min=3)
    visitor = _visitor()
    codes = [
        client.post("/checkout", json=_checkout_body(), headers=_h(visitor)).status_code
        for _ in range(4)
    ]
    assert codes == [200, 200, 200, 429]


def test_consent_changes_are_rate_limited() -> None:
    client = _client(consent_changes_per_10min=2)
    visitor = _visitor()
    codes = [
        client.post("/visitor/consent", json={"consent": True}, headers=_h(visitor)).status_code
        for _ in range(3)
    ]
    assert codes == [200, 200, 429]
    assert client.get("/visitor/consent", headers=_h(visitor)).status_code == 200  # reads free


# Size limits ----------------------------------------------------------------------------


def test_oversized_bodies_are_refused_with_413(client: TestClient) -> None:
    visitor = _visitor()
    huge = {"threadId": "t-1", "runId": "r", "messages": [{"id": "1", "role": "user",
            "content": "x" * (300 * 1024)}]}  # fmt: skip
    assert client.post("/agent", json=huge, headers=_h(visitor)).status_code == 413
    padded = _checkout_body(contact={"name": "A", "email": "a@b.co", "pad": "x" * 20_000})
    assert client.post("/checkout", json=padded, headers=_h(visitor)).status_code == 413


def test_streamed_bodies_without_a_length_are_capped(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"consent": true, "pad": "'
        for _ in range(64):
            yield b"x" * 1024
        yield b'"}'

    response = client.post(
        "/visitor/consent",
        content=chunks(),
        headers={**_h(_visitor()), "Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_agent_conversation_size_and_thread_id_are_bounded() -> None:
    client = _client(agent_max_messages=3)
    visitor = _visitor()
    messages = [{"id": str(i), "role": "user", "content": "hi"} for i in range(4)]
    body = {"threadId": "t-x", "runId": "r", "state": {}, "tools": [], "context": [],
            "forwardedProps": {}, "messages": messages}  # fmt: skip
    assert client.post("/agent", json=body, headers=_h(visitor)).status_code == 413
    long_thread = {**body, "messages": messages[:1], "threadId": "t" * 200}
    assert client.post("/agent", json=long_thread, headers=_h(visitor)).status_code == 422


def test_normal_turns_still_work_under_the_limits(client: TestClient) -> None:
    events = _run(client, f"t-{uuid.uuid4().hex}", QUICK, _visitor())
    assert _cards(events, "PriceBreakdown")[0]["priceUsd"] == 315


# Headers and readiness --------------------------------------------------------------------


def test_security_headers_and_no_store(client: TestClient) -> None:
    health = client.get("/health")
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "no-referrer"
    me = client.get("/staff/me", headers=_h())
    assert me.headers["cache-control"] == "no-store"
    checkout = client.post("/checkout", json=_checkout_body(), headers=_h(_visitor()))
    assert checkout.headers["cache-control"] == "no-store"
    forbidden = client.get("/staff/me")
    assert forbidden.status_code == 403
    assert forbidden.headers["x-content-type-options"] == "nosniff"


def test_ready_reveals_details_only_to_the_web_server(client: TestClient) -> None:
    assert client.get("/ready").json() == {"status": "ready"}
    assert client.get("/ready", headers={"X-Mira-Internal": "wrong"}).json() == {"status": "ready"}
    detailed = client.get("/ready", headers=_h()).json()
    assert detailed["status"] == "ready"
    assert detailed["public_documents"] > 0
    assert detailed["durable_state"] is False


def test_callers_naming_no_visitor_share_one_allowance() -> None:
    client = _client(agent_turns_per_5min=1, rate_limit_ip_multiplier=2)
    codes = [client.post("/agent", json={}, headers=_h()).status_code for _ in range(3)]
    assert codes == [422, 422, 429]  # omitting the visitor header is not a way around limits
    assert client.post("/agent", json={}, headers=_h(_visitor())).status_code == 422
