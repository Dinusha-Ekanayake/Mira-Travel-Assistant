"""Eval report and judge calibration tooling, on synthetic results (no model, no agent)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.config import REPO_ROOT, Settings
from app.evals.calibration import calibrate, export_label_sheet
from app.evals.cases import Case, Expected, Turn
from app.evals.checks import CheckResult
from app.evals.judge import JudgeResult
from app.evals.report import build_report, to_markdown
from app.evals.runner import CaseResult, RunResult
from app.llm.usage import UsageRecord

# The configured default, fast and strong (judge) models, as priced in evals/tariff.json.
SONNET = str(Settings.model_fields["model_default"].default)
HAIKU = str(Settings.model_fields["model_fast"].default)
OPUS = str(Settings.model_fields["model_strong"].default)


def _case(case_id: str, requirement: Any, bucket: Any) -> Case:
    return Case(
        id=case_id,
        category="t",
        requirement=requirement,
        bucket=bucket,
        turns=[Turn(text="hi")],
        expected=Expected(type="checks"),
    )


def _usage(call: str, model: str, tokens_in: int, tokens_out: int, ms: int = 100) -> UsageRecord:
    return UsageRecord(
        call=call,
        model=model,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        latency_ms=ms,
        outcome="ok",
    )


def _run(case_id: str, n: int, *, failures: list[str] | None = None, **kw: Any) -> RunResult:
    checks = kw.pop("checks", None)
    return RunResult(
        case_id=case_id,
        run=n,
        passed=not failures,
        checks=checks,
        judge=kw.pop("judge", None),
        transcript=kw.pop("transcript", f"USER: hi\nMIRA: run {n}"),
        usage=kw.pop("usage", []),
        failures=failures or [],
    )


def _results() -> list[CaseResult]:
    quote_ok = CheckResult(passed=True, quote_correct=True)
    handoff_ok = CheckResult(passed=True, handoff_correct=True)
    handoff_bad = CheckResult(passed=False, handoff_correct=False, failures=["no hand-off"])
    invented = CheckResult(passed=False, invented_price=True, failures=["price in text"])
    return [
        CaseResult(
            _case("C1", "R5", "seed"),
            [
                _run("C1", 1, checks=quote_ok, usage=[_usage("answer", SONNET, 1_000_000, 0)]),
                _run("C1", 2, checks=quote_ok, usage=[_usage("answer", SONNET, 0, 100_000)]),
            ],
        ),
        CaseResult(
            _case("C2", "R6", "core"),
            [
                _run("C2", 1, checks=handoff_ok, usage=[_usage("router", HAIKU, 2_000_000, 0)]),
                _run("C2", 2, checks=handoff_bad, failures=["no hand-off | twice"]),
            ],
        ),
        CaseResult(
            _case("C3", "GUARD", "extended"),
            [
                _run(
                    "C3",
                    1,
                    judge=JudgeResult("error", "judge unavailable: timeout"),
                    failures=["judge error: judge unavailable: timeout"],
                    usage=[_usage("judge", OPUS, 100_000, 10_000), _usage("x", "other/m", 9, 9)],
                )
            ],
        ),
        CaseResult(
            _case("C4", "R4", "core"),
            [
                _run(
                    "C4",
                    1,
                    checks=invented,
                    judge=JudgeResult("fail", "made up a price"),
                    failures=["price in text", "judge fail: made up a price"],
                )
            ],
        ),
    ]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "a.txt").write_text("x", encoding="utf-8")
    return Settings(_env_file=None, dataset_root=dataset, tracing_enabled=False)  # type: ignore[call-arg]


@pytest.fixture
def report(settings: Settings) -> dict[str, Any]:
    return build_report(_results(), settings, runs=2, judge_used=True)


def test_report_totals_and_stability(report: dict[str, Any]) -> None:
    assert report["totals"] == {
        "unique_cases": 4,
        "total_runs": 6,
        "cases_pass_all_runs": 1,
        "unstable_cases": ["C2"],
        "runs_with_infrastructure_errors": 1,
    }
    assert report["by_requirement"]["R5"] == {
        "cases": 1,
        "cases_pass_all_runs": 1,
        "runs": 2,
        "runs_passed": 2,
    }
    assert report["by_requirement"]["R6"]["runs_passed"] == 1
    assert "R1" not in report["by_requirement"]  # requirements with no cases are left out
    assert report["by_bucket"]["core"] == {"cases": 2, "cases_pass_all_runs": 0}
    assert report["by_bucket"]["seed"] == {"cases": 1, "cases_pass_all_runs": 1}


def test_report_pricing_counts(report: dict[str, Any]) -> None:
    assert report["pricing"] == {
        "quote_runs": 2,
        "quote_runs_correct": 2,
        "runs_with_invented_price": 1,
        "handoff_runs": 2,
        "handoff_runs_correct": 1,
    }


def test_spend_comes_from_the_tariff(report: dict[str, Any]) -> None:
    """Default model $2/$10 and fast model $0.10 per million tokens for the agent, strong
    model $4/$20 for the judge (evals/tariff.json); a model missing from it costs nothing."""
    tariff = json.loads((REPO_ROOT / "evals" / "tariff.json").read_text("utf-8"))
    rates = tariff["usd_per_mtok"]
    assert rates[SONNET] == {"input": 2.0, "output": 10.0}
    spend = report["spend"]
    assert spend["agent_est_usd"] == pytest.approx(2.0 + 1.0 + 0.2)
    assert spend["judge_est_usd"] == pytest.approx(0.4 + 0.2)
    routes = {(r["call"], r["model"]): r for r in spend["by_route"]}
    assert routes[("answer", SONNET)]["calls"] == 2
    assert routes[("answer", SONNET)]["est_usd"] == pytest.approx(3.0)
    assert routes[("x", "other/m")]["est_usd"] == 0
    assert [r["call"] for r in spend["by_route"]] == sorted(r["call"] for r in spend["by_route"])
    assert report["meta"]["tariff_date"] == tariff["date"]


def test_report_meta(report: dict[str, Any], settings: Settings) -> None:
    meta = report["meta"]
    assert meta["booking_date"] == "2026-11-19"
    assert meta["runs_per_chat_case"] == 2
    assert meta["judge"] is True
    assert meta["tracing"] is False
    assert meta["models"]["default"] == settings.model_default
    assert len(meta["rubric_sha"]) == 12
    assert len(meta["dataset_hash"]) == 16


def test_p95_latency_uses_the_nearest_rank(settings: Settings) -> None:
    """Regression: with 20 calls the p95 was the slowest call, not the 19th."""
    runs = [_run("C1", n, usage=[_usage("answer", SONNET, 1, 1, ms=n * 10)]) for n in range(1, 21)]
    report = build_report([CaseResult(_case("C1", "R5", "seed"), runs)], settings, runs=20,
                          judge_used=False)  # fmt: skip
    [row] = report["spend"]["by_route"]
    assert row["p95_ms"] == 190
    assert row["p50_ms"] == 105
    single = build_report(
        [CaseResult(_case("C1", "R5", "seed"), runs[:1])], settings, runs=1, judge_used=False
    )
    assert single["spend"]["by_route"][0]["p95_ms"] == 10


def test_markdown_headline_tables_and_planned_section(report: dict[str, Any]) -> None:
    md = to_markdown(report, ["X-1", "X-2"])
    assert "- Unique cases: **4**, total runs: **6**" in md
    assert "- Cases passing every run: **1/4 (25%)**" in md
    assert "- Quote accuracy: **2/2 (100%)** of quote runs" in md
    assert "- Correct missing-rate hand-offs: **1/2 (50%)**" in md
    assert "- Unstable cases (mixed results across runs): C2" in md
    assert "**1**" in md.split("infrastructure errors")[1].split("\n")[0]
    assert "agent $3.2000, judge $0.6000" in md
    assert "| R6 | 0/1 (0%) | 1/2 (50%) |" in md
    assert "| C2 | R6 | core | 1/2 | no hand-off / twice |" in md
    assert md.endswith("## Planned, not yet run\n\nX-1, X-2\n")
    assert "Planned, not yet run" not in to_markdown(report, [])


def test_markdown_without_runs_says_not_applicable(settings: Settings) -> None:
    empty = build_report([], settings, runs=1, judge_used=False)
    md = to_markdown(empty, [])
    assert "Quote accuracy: **n/a**" in md
    assert "Unstable cases (mixed results across runs): none" in md


# Calibration ---------------------------------------------------------------------------


def _write_report(tmp_path: Path, report: dict[str, Any]) -> Path:
    path = tmp_path / "eval-1.json"
    path.write_text(json.dumps(report, default=str), encoding="utf-8")
    return path


def test_label_sheet_has_one_row_per_judged_run_and_keeps_labels(
    tmp_path: Path, report: dict[str, Any]
) -> None:
    report_path = _write_report(tmp_path, report)
    out = tmp_path / "labels.jsonl"
    assert export_label_sheet(report_path, out).startswith("2 rows added")
    rows = [json.loads(line) for line in out.read_text("utf-8").splitlines()]
    assert [(r["case_id"], r["judge_verdict"], r["human_label"]) for r in rows] == [
        ("C3", "error", None),
        ("C4", "fail", None),
    ]
    assert rows[1]["rubric_sha"] == report["meta"]["rubric_sha"]
    rows[1]["human_label"] = "fail"
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert export_label_sheet(report_path, out).startswith("0 rows added")
    again = [json.loads(line) for line in out.read_text("utf-8").splitlines()]
    assert again[1]["human_label"] == "fail"  # a person's label is never overwritten


def _label(case_id: str, human: str | None, judge: str, run: int = 1) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "run": run,
        "report": "eval-1.json",
        "rubric_sha": "abc123def456",
        "transcript": "",
        "judge_verdict": judge,
        "judge_reason": f"reason {case_id}",
        "human_label": human,
        "labeller": "staff",
        "note": None,
    }


def _labels(tmp_path: Path, rows: list[dict[str, Any]]) -> Path:
    path = tmp_path / "labels.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def test_calibrate_reports_agreement_kappa_balance_and_disagreements(tmp_path: Path) -> None:
    rows = (
        [_label(f"P{i}", "pass", "pass") for i in range(6)]
        + [_label(f"F{i}", "fail", "fail") for i in range(2)]
        + [_label("D1", "pass", "fail"), _label("D2", "pass", "fail")]
        + [_label("E1", "fail", "error"), _label("U1", None, "pass")]
    )
    text = calibrate(_labels(tmp_path, rows))
    assert "Labelled rows: 11 of 12 (usable 10)" in text
    assert "Agreement: 8/10 (80%)" in text
    assert "Cohen's kappa: 0.55" in text  # (0.8 - 0.56) / (1 - 0.56)
    assert "Human class balance: pass 8, fail 2" in text
    assert "Rubric versions: ['abc123def456']" in text
    assert "  D1 run 1: human pass, judge fail (reason D1)" in text
    assert "E1" not in text


def test_calibrate_without_labels_or_usable_pairs(tmp_path: Path) -> None:
    assert calibrate(_labels(tmp_path, [_label("U1", None, "pass")])).startswith(
        "No human labels yet"
    )
    # Regression: every labelled row having a judge error used to divide by zero.
    text = calibrate(_labels(tmp_path, [_label("E1", "pass", "error")]))
    assert "usable 0" in text
    assert "cannot be measured" in text


def test_calibrate_with_full_agreement_lists_no_disagreements(tmp_path: Path) -> None:
    text = calibrate(_labels(tmp_path, [_label("A", "pass", "pass"), _label("B", "fail", "fail")]))
    assert "Agreement: 2/2 (100%)" in text
    assert "Cohen's kappa: 1.00" in text
    assert text.endswith("Disagreements:\n  none")
