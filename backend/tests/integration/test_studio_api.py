"""Content studio over HTTP (R8): sessions, CSRF, roles, the review pause and reindexing."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.router import Intent
from app.api.main import create_app
from app.config import Settings
from tests.support.fake_llm import FakeLLM, router_output
from tests.unit.test_studio import NEW_TOUR

pytestmark = pytest.mark.dataset

TOKEN = "internal-test-token-0123456789"
WRITE = {"X-Mira-Internal": TOKEN, "X-Mira-CSRF": "1"}
READ = {"X-Mira-Internal": TOKEN}


def _client() -> TestClient:
    settings = Settings(
        _env_file=None,
        today=date(2026, 11, 19),
        tracing_enabled=False,
        internal_token=SecretStr(TOKEN),
        session_secret=SecretStr("s" * 40),
        agent_password=SecretStr("agent-pass"),
        approver_password=SecretStr("approver-pass"),
    )
    llm = FakeLLM({"router": lambda _: router_output(Intent.UNCLEAR)})
    return TestClient(create_app(settings, llm=llm))


@pytest.fixture
def clients() -> tuple[TestClient, TestClient]:
    """Two browsers sharing one app: an agent and an approver."""
    agent = _client()
    approver = TestClient(agent.app)
    for client, user in ((agent, "agent"), (approver, "approver")):
        signed = client.post(
            "/staff/login", json={"username": user, "password": f"{user}-pass"}, headers=WRITE
        )
        assert signed.status_code == 200
    return agent, approver


def test_anonymous_and_cross_site_requests_are_refused() -> None:
    client = _client()
    assert client.get("/staff/studio/documents", headers=READ).status_code == 401
    client.post("/staff/login", json={"username": "agent", "password": "agent-pass"}, headers=WRITE)
    no_csrf = client.post("/staff/studio/revisions", json={"markdown": NEW_TOUR}, headers=READ)
    assert no_csrf.status_code == 403


def test_draft_review_publish_and_rollback_over_http(
    clients: tuple[TestClient, TestClient],
) -> None:
    agent, approver = clients
    created = agent.post("/staff/studio/revisions", json={"markdown": NEW_TOUR}, headers=WRITE)
    assert created.status_code == 201, created.text
    rev = created.json()
    assert rev["status"] == "draft"
    assert rev["doc_id"] == "T17"
    assert "no_costing_row" in {f["code"] for f in rev["findings"]}

    detail = agent.get(f"/staff/studio/revisions/{rev['revision_id']}", headers=READ).json()
    assert detail["preview"]["title"] == "Kalpitiya Lagoon Kayak Day"
    assert any(line.startswith("+# Kalpitiya") for line in detail["diff"])

    rid = rev["revision_id"]
    submitted = agent.post(f"/staff/studio/revisions/{rid}/submit", headers=WRITE)
    assert submitted.json()["status"] == "in_review"
    denied = agent.post(f"/staff/studio/revisions/{rid}/approve", json={}, headers=WRITE)
    assert denied.status_code == 403
    documents = {d["doc_id"] for d in agent.get("/staff/studio/documents", headers=READ).json()}
    assert "T17" not in documents  # paused for review: not live, not searchable

    published = approver.post(
        f"/staff/studio/revisions/{rid}/approve", json={"note": "ok"}, headers=WRITE
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"
    listing = {d["doc_id"]: d for d in agent.get("/staff/studio/documents", headers=READ).json()}
    assert listing["T17"]["is_public"]
    assert listing["T17"]["live_version"] == 1
    catalogue = agent.app.state.studio._catalogue  # type: ignore[attr-defined]
    assert catalogue.search("kayak lagoon Kalpitiya")[0].doc_id == "T17"

    v2 = agent.post(
        "/staff/studio/revisions",
        json={"doc_id": "T17", "markdown": NEW_TOUR.replace("sunrise", "sunset")},
        headers=WRITE,
    ).json()
    agent.post(f"/staff/studio/revisions/{v2['revision_id']}/submit", headers=WRITE)
    approver.post(f"/staff/studio/revisions/{v2['revision_id']}/approve", json={}, headers=WRITE)
    rolled = approver.post(
        "/staff/studio/documents/T17/rollback", json={"to_revision_id": rid}, headers=WRITE
    )
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["restored_from"] == rid
    page = agent.get("/staff/studio/documents/T17", headers=READ).json()
    assert "sunrise" in page["markdown"]
    assert [h["status"] for h in page["history"]] == ["published", "superseded", "superseded"]
    assert {e["action"] for e in page["events"]} >= {"published", "rolled_back", "submitted"}


def test_blocked_revision_returns_its_findings(clients: tuple[TestClient, TestClient]) -> None:
    agent, _ = clients
    rev = agent.post(
        "/staff/studio/revisions",
        json={"markdown": NEW_TOUR + "\nNow only USD 49!\n"},
        headers=WRITE,
    ).json()
    assert rev["blocked"]
    refused = agent.post(f"/staff/studio/revisions/{rev['revision_id']}/submit", headers=WRITE)
    assert refused.status_code == 422
    assert "embedded_price" in {f["code"] for f in refused.json()["findings"]}


def test_bad_identifiers_are_rejected_before_the_service(
    clients: tuple[TestClient, TestClient],
) -> None:
    agent, _ = clients
    assert agent.get("/staff/studio/documents/../etc", headers=READ).status_code == 404
    assert agent.get("/staff/studio/revisions/R-nothex", headers=READ).status_code == 422
    assert agent.get("/staff/studio/revisions/R-0000000000", headers=READ).status_code == 404
