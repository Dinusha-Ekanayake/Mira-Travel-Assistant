"""Runs the suite: chat cases through the real agent (N independent runs each), pytest
cases once, then code checks, the judge, usage metering and the report data.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.config import REPO_ROOT, Settings
from app.content.catalogue import load_catalogue
from app.evals.cases import Case
from app.evals.checks import CheckResult, check, published_amounts
from app.evals.driver import Driver, Transcript
from app.evals.judge import Judge, JudgeResult
from app.llm.client import LLMClient
from app.llm.usage import UsageRecord, get_meter
from app.observability.tracing import get_tracing
from app.visitors.store import InMemoryVisitorStore

BOOKING_DATE = date(2026, 11, 19)  # the date the brief's expected results assume
BACKEND_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class RunResult:
    case_id: str
    run: int
    passed: bool
    checks: CheckResult | None
    judge: JudgeResult | None
    transcript: str
    usage: list[UsageRecord]
    trace_urls: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    turn_ms: list[float] = field(default_factory=list)  # end-to-end time of each turn


@dataclass
class CaseResult:
    case: Case
    runs: list[RunResult]

    @property
    def passed_all(self) -> bool:
        return bool(self.runs) and all(r.passed for r in self.runs)

    @property
    def stable(self) -> bool:
        return len({r.passed for r in self.runs}) <= 1


MODEL_ROUTES = ("default", "fast", "strong")


def eval_settings(
    *,
    tracing: bool,
    models: dict[str, str] | None = None,
    pricing_overrides: Path | None = None,
    base: Settings | None = None,
) -> Settings:
    """Real model access from .env, a fixed booking date and a disposable in-memory store.

    ``models`` maps a route (default, fast, strong) to a model id for this run only, for
    the routing comparison. ``pricing_overrides`` switches the run to the isolated demo
    environment with that override file; it is the operator's explicit opt-in.
    """
    base = base if base is not None else Settings()
    update: dict[str, Any] = {
        "today": BOOKING_DATE,
        "database_url": None,
        "tracing_enabled": tracing,
    }
    for route, model in (models or {}).items():
        if route not in MODEL_ROUTES:
            raise ValueError(f"unknown model route {route!r}")
        update[f"model_{route}"] = model
    if pricing_overrides is not None:
        update["env"] = "demo"
        update["pricing_overrides"] = pricing_overrides
    return base.model_copy(update=update)


def _trace_urls(t: Transcript) -> list[str]:
    tracing = get_tracing()
    ids = {q.trace_id for q in t.quotes} | {e.trace_id for e in t.enquiries}
    return sorted(u for u in (tracing.trace_url(i) for i in ids if i) if u)


def run_chat_cases(
    cases: list[Case],
    *,
    runs: int,
    settings: Settings,
    use_judge: bool,
    progress: Any = print,
    llm: Any | None = None,
) -> list[CaseResult]:
    """Play each case ``runs`` times through the real app. ``llm`` replaces the model
    client (tests pass a scripted fake); unset, the app calls the configured models."""
    store = InMemoryQuoteStore()
    app = create_app(settings, llm=llm, store=store, visitors=InMemoryVisitorStore())
    catalogue = load_catalogue(settings.content_root)
    allowed = published_amounts([s.text for d in catalogue.public_documents() for s in d.sections])
    judge = Judge(LLMClient(settings), REPO_ROOT / "evals" / "rubric.md") if use_judge else None
    token = settings.internal_token.get_secret_value() if settings.internal_token else None
    results: list[CaseResult] = []
    with TestClient(app) as client:
        driver = Driver(client, store, token)
        for case in cases:
            case_runs: list[RunResult] = []
            for n in range(1, runs + 1):
                mark = get_meter().mark()
                transcript = driver.play(case, n)
                checked = check(case, transcript, allowed)
                verdict: JudgeResult | None = None
                if judge is not None and case.judged and case.expected is not None:
                    verdict = asyncio.run(
                        judge.grade(case.expected.behaviour or "", transcript.summary())
                    )
                failures = list(checked.failures)
                if verdict is not None and verdict.verdict != "pass":
                    failures.append(f"judge {verdict.verdict}: {verdict.reason}")
                case_runs.append(
                    RunResult(
                        case_id=case.id,
                        run=n,
                        passed=not failures,
                        checks=checked,
                        judge=verdict,
                        transcript=transcript.summary(),
                        usage=get_meter().since(mark),
                        trace_urls=_trace_urls(transcript),
                        failures=failures,
                        turn_ms=[t.latency_ms for t in transcript.turns],
                    )
                )
                progress(f"{case.id} run {n}: {'PASS' if not failures else 'FAIL'}")
            results.append(CaseResult(case, case_runs))
    get_tracing().flush()
    return results


def run_pytest_cases(cases: list[Case], progress: Any = print) -> list[CaseResult]:
    """Run the named tests once and map each case to whether all its tests passed."""
    nodes = sorted({n for c in cases for n in c.pytest})
    if not nodes:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        junit = Path(tmp) / "junit.xml"
        subprocess.run(  # noqa: S603 - fixed interpreter and our own test ids
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:warnings",
                f"--junitxml={junit}",
                *nodes,
            ],
            cwd=BACKEND_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        outcome = _junit_outcomes(junit) if junit.exists() else {}
    results: list[CaseResult] = []
    for case in cases:
        missing = [n for n in case.pytest if n not in outcome]
        failed = [n for n in case.pytest if outcome.get(n) is False]
        failures = [f"test not found: {n}" for n in missing] + [f"test failed: {n}" for n in failed]
        run = RunResult(
            case_id=case.id,
            run=1,
            passed=not failures,
            checks=None,
            judge=None,
            transcript="",
            usage=[],
            failures=failures,
        )
        progress(f"{case.id} (pytest): {'PASS' if run.passed else 'FAIL'}")
        results.append(CaseResult(case, [run]))
    return results


def _node_prefix(classname: str, root: Path) -> str:
    """'tests.unit.test_x.TestThing' -> 'tests/unit/test_x.py::TestThing'.

    The module is the longest dotted prefix that is a file under ``root``; what follows
    is the (possibly nested) test class. Without the file, a part that starts with an
    upper-case letter is taken as the first class, as pytest names them.
    """
    parts = [p for p in classname.split(".") if p]
    split = None
    for i in range(len(parts), 0, -1):
        if (root / ("/".join(parts[:i]) + ".py")).is_file():
            split = i
            break
    if split is None:
        split = next((i for i, p in enumerate(parts) if p[:1].isupper()), len(parts))
    module = "/".join(parts[:split]) + ".py"
    return "::".join([module, *parts[split:]])


def _junit_outcomes(path: Path, root: Path = BACKEND_ROOT) -> dict[str, bool]:
    """Map 'tests/x.py::test_name[param]' (or 'tests/x.py::Class::test_name') to passed."""
    outcome: dict[str, bool] = {}
    for tc in ET.parse(path).getroot().iter("testcase"):  # noqa: S314 - our own pytest output
        node = f"{_node_prefix(tc.get('classname') or '', root)}::{tc.get('name')}"
        failed = any(child.tag in {"failure", "error"} for child in tc)
        skipped = any(child.tag == "skipped" for child in tc)
        outcome[node] = not failed and not skipped
        base = node.split("[", 1)[0]  # a parametrised test passes only if every case passes
        outcome[base] = outcome.get(base, True) and outcome[node]
    return outcome
