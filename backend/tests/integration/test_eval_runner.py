"""The eval runner end to end: a seed case played through ``create_app`` and the real
``/agent`` stream by the Driver, with the scripted model in place of a real one."""

from __future__ import annotations

from typing import Any

import pytest

from app.agent.router import Intent
from app.config import DEFAULT_DATASET_ROOT, REPO_ROOT, Settings
from app.evals.cases import Case, load_cases
from app.evals.report import build_report
from app.evals.runner import eval_settings, run_chat_cases
from tests.support.agent_wire import settings as wire_settings
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

S02_TEXT = (
    "How much is the Sigiriya and Minneriya day tour from Kandy for 2 adults on 10 January 2027?"
)
EXAMPLE_OVERRIDES = REPO_ROOT / "config" / "pricing_overrides.example.yaml"


def _cases(*ids: str) -> list[Case]:
    cases = load_cases(
        DEFAULT_DATASET_ROOT / "evals" / "eval_seed.jsonl", REPO_ROOT / "evals" / "cases.jsonl"
    )
    by_id = {c.id: c for c in cases}
    return [by_id[i] for i in ids]


def _fake_llm() -> FakeLLM:
    quote = router_output(
        Intent.QUOTE, tour_id="T01", adults=2, child_ages=[], date_text="10 January 2027"
    )
    return FakeLLM({"router": lambda text: quote if text == S02_TEXT else router_output()})


def _settings(**kw: Any) -> Settings:
    return eval_settings(tracing=False, base=wire_settings(), **kw)


def test_seed_case_produces_a_passing_result_record() -> None:
    lines: list[str] = []
    [result] = run_chat_cases(
        _cases("S02"),
        runs=2,
        settings=_settings(),
        use_judge=False,
        progress=lines.append,
        llm=_fake_llm(),
    )
    assert result.case.id == "S02"
    assert [r.run for r in result.runs] == [1, 2]
    for run in result.runs:
        assert run.failures == []
        assert run.passed
        assert run.checks is not None
        assert run.checks.quote_correct is True
        assert run.judge is None
        assert "TRAVELLER: How much is the Sigiriya" in run.transcript
        assert "[UI PriceBreakdown]" in run.transcript
        assert len(run.turn_ms) == 1
        assert run.turn_ms[0] > 0
    assert lines == ["S02 run 1: PASS", "S02 run 2: PASS"]
    report = build_report([result], _settings(), runs=2, judge_used=False)
    assert report["totals"]["cases_pass_all_runs"] == 1
    assert report["pricing"]["quote_runs_correct"] == 2
    assert report["latency"]["quick_booker_conversations"]["count"] == 2


def test_demo_case_passes_under_the_example_overrides_and_baseline_s02_does_not() -> None:
    demo_settings = _settings(pricing_overrides=EXAMPLE_OVERRIDES)
    assert demo_settings.env == "demo"
    results = run_chat_cases(
        _cases("DEMO-DAY-MARGIN-25", "S02"),
        runs=1,
        settings=demo_settings,
        use_judge=False,
        progress=lambda _: None,
        llm=_fake_llm(),
    )
    by_id = {r.case.id: r for r in results}
    assert by_id["DEMO-DAY-MARGIN-25"].passed_all  # $295 under a 25% day-tour margin
    # The baseline $315 expectation is pinned to the workbook, so it fails here; that is
    # why a run with overrides skips it.
    s02 = by_id["S02"].runs[0]
    assert not s02.passed
    assert s02.checks is not None
    assert s02.checks.quote_correct is False

    [baseline] = run_chat_cases(
        _cases("DEMO-DAY-MARGIN-25"),
        runs=1,
        settings=_settings(),
        use_judge=False,
        progress=lambda _: None,
        llm=_fake_llm(),
    )
    assert not baseline.passed_all  # $315 without the override
