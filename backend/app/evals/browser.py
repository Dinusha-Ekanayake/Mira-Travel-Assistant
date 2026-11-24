"""Browser-checked eval cases: run named Playwright tests and map them to cases.

A case lists tests as ``e2e/<file>.spec.ts::<test title>``. A case passes when every
listed test passed in at least one Playwright project (desktop, mobile) and failed in
none. If the web app is not running, the case records an infrastructure error rather
than a Mira failure, so an unstarted server is never reported as a broken feature.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections import defaultdict
from typing import Any

import httpx

from app.config import REPO_ROOT
from app.evals.cases import Case

WEB_ROOT = REPO_ROOT / "web"
DEFAULT_WEB_URL = "http://127.0.0.1:3100"
TIMEOUT_SECONDS = 600


def collect_outcomes(report: dict[str, Any]) -> dict[str, bool]:
    """Map ``e2e/<file>::<title>`` to passed, from Playwright's JSON reporter output."""
    statuses: dict[str, list[str]] = defaultdict(list)

    def walk(suite: dict[str, Any]) -> None:
        for spec in suite.get("specs", []):
            key = f"e2e/{spec['file']}::{spec['title']}"
            statuses[key] += [t.get("status", "unexpected") for t in spec.get("tests", [])]
        for child in suite.get("suites", []):
            walk(child)

    for suite in report.get("suites", []):
        walk(suite)
    return {
        key: "expected" in found and not ({"unexpected", "flaky"} & set(found))
        for key, found in statuses.items()
    }


def _web_up(url: str) -> bool:
    try:
        return httpx.get(url, timeout=5).status_code < 500
    except httpx.HTTPError:
        return False


def run_browser_cases(cases: list[Case], progress: Any = print) -> list[Any]:
    from app.evals.runner import CaseResult, RunResult  # avoid a circular import

    if not cases:
        return []
    url = os.environ.get("MIRA_WEB_URL", DEFAULT_WEB_URL)
    npx = shutil.which("npx")
    outcome: dict[str, bool] = {}
    problem = None
    if npx is None:
        problem = "run failed: npx not found"
    elif not _web_up(url):
        problem = f"run failed: web app not reachable at {url} (start the API and web first)"
    else:
        files = sorted({name.split("::", 1)[0] for c in cases for name in c.playwright})
        completed = subprocess.run(  # noqa: S603 - fixed tool and our own spec paths
            [npx, "playwright", "test", *files, "--reporter=json"],
            cwd=WEB_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
        try:
            outcome = collect_outcomes(json.loads(completed.stdout))
        except json.JSONDecodeError:
            problem = "run failed: Playwright produced no report"
    results = []
    for case in cases:
        failures = [problem] if problem else []
        if not problem:
            failures += [f"test not found: {n}" for n in case.playwright if n not in outcome]
            failures += [f"test failed: {n}" for n in case.playwright if outcome.get(n) is False]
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
        progress(f"{case.id} (browser): {'PASS' if run.passed else 'FAIL'}")
        results.append(CaseResult(case, [run]))
    return results
