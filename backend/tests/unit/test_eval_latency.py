"""Eval report additions: end-to-end turn latency, skipped cases and the source commit."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.evals.cases import Case, Expected, Turn
from app.evals.report import ONE_MINUTE_MS, build_report, latency_summary, to_markdown
from app.evals.runner import CaseResult, RunResult


def _case(case_id: str) -> Case:
    return Case(
        id=case_id,
        category="t",
        requirement="R1",
        bucket="core",
        turns=[Turn(text="hi")],
        expected=Expected(type="checks"),
    )


def _timed(case_id: str, *runs: list[float]) -> CaseResult:
    return CaseResult(
        _case(case_id),
        [
            RunResult(case_id, n, True, None, None, "", [], turn_ms=ms)
            for n, ms in enumerate(runs, 1)
        ],
    )


def test_latency_percentiles_overall_and_for_quick_bookers() -> None:
    results = [
        _timed("S02", [1000.0], [3000.0]),
        _timed("DISC-QUICK-COMPLETE", [2000.0]),
        _timed("DISC-THREE-QUESTIONS", [500.0, 700.0, 90_000.0]),
    ]
    latency = latency_summary(results)
    assert latency["turns"] == {"count": 6, "p50_ms": 1500, "p95_ms": 90_000, "max_ms": 90_000}
    assert latency["quick_booker_turns"] == {
        "count": 3,
        "p50_ms": 2000,
        "p95_ms": 3000,
        "max_ms": 3000,
    }
    assert latency["quick_booker_conversations"]["p95_ms"] == 3000
    assert latency["under_one_minute"] is True


def test_quick_booker_conversation_is_timed_end_to_end() -> None:
    """Two 35-second turns are each under a minute, but the conversation is not."""
    latency = latency_summary([_timed("S02", [35_000.0, 35_000.0])])
    assert latency["quick_booker_turns"]["max_ms"] < ONE_MINUTE_MS
    assert latency["quick_booker_conversations"]["p95_ms"] == 70_000
    assert latency["under_one_minute"] is False


def test_latency_without_timed_runs_is_not_measured() -> None:
    latency = latency_summary(
        [
            CaseResult(
                _case("PRICE-GOLDEN"), [RunResult("PRICE-GOLDEN", 1, True, None, None, "", [])]
            )
        ]
    )
    assert latency["turns"]["count"] == 0
    assert latency["turns"]["p95_ms"] is None
    assert latency["under_one_minute"] is None


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "a.txt").write_text("x", encoding="utf-8")
    return Settings(_env_file=None, dataset_root=dataset, tracing_enabled=False)  # type: ignore[call-arg]


def test_report_shows_latency_and_skipped_cases(settings: Settings) -> None:
    data = build_report(
        [_timed("S02", [12_000.0])],
        settings,
        runs=1,
        judge_used=False,
        skipped={"DEMO-DAY-MARGIN-25": "demo case"},
    )
    assert data["latency"]["under_one_minute"] is True
    md = to_markdown(data, [])
    assert "## End-to-end latency" in md
    assert "| Quick-booker conversations | 1 | 12.0 s | 12.0 s | 12.0 s |" in md
    assert "Under-one-minute goal (p95 of quick-booker conversations): met." in md
    assert "| DEMO-DAY-MARGIN-25 | demo case |" in md
    empty = to_markdown(build_report([], settings, runs=1, judge_used=False), [])
    assert "not measured (no quick-booker runs)" in empty
    assert "Skipped in this run" not in empty


# Source commit -----------------------------------------------------------------------------


def test_commit_and_tree_state_come_from_the_environment_first(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIRA_GIT_COMMIT", "abc1234")
    monkeypatch.setenv("MIRA_GIT_CLEAN", "true")
    meta = build_report([], settings, runs=1, judge_used=False)["meta"]
    assert (meta["commit"], meta["working_tree_clean"]) == ("abc1234", True)
    monkeypatch.setenv("MIRA_GIT_CLEAN", "false")
    meta = build_report([], settings, runs=1, judge_used=False)["meta"]
    assert meta["working_tree_clean"] is False
    assert "(working tree had uncommitted changes)" in to_markdown(
        build_report([], settings, runs=1, judge_used=False), []
    )


def test_without_git_or_environment_the_commit_is_unknown(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As in the Docker image, where .git is not copied in."""
    import app.evals.report as report_module

    monkeypatch.delenv("MIRA_GIT_COMMIT", raising=False)
    monkeypatch.setenv("MIRA_GIT_CLEAN", "")
    monkeypatch.setattr(report_module, "_git", lambda *args: None)
    data = build_report([], settings, runs=1, judge_used=False)
    assert (data["meta"]["commit"], data["meta"]["working_tree_clean"]) == ("unknown", None)
    assert "(working tree state unknown)" in to_markdown(data, [])


def test_git_is_used_when_the_environment_is_empty(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.evals.report as report_module

    monkeypatch.setenv("MIRA_GIT_COMMIT", " ")
    monkeypatch.delenv("MIRA_GIT_CLEAN", raising=False)
    answers = {("rev-parse", "--short", "HEAD"): "def5678", ("status", "--porcelain"): ""}
    monkeypatch.setattr(report_module, "_git", lambda *args: answers[args])
    meta = build_report([], settings, runs=1, judge_used=False)["meta"]
    assert (meta["commit"], meta["working_tree_clean"]) == ("def5678", True)
