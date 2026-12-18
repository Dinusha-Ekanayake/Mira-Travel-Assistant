"""The eval command line: flags, case selection, model and pricing overrides, calibration.

``run`` is exercised end to end with the runners replaced, so no model is called and no
test subprocess starts; what reaches the runners and the report is what is checked.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from app.config import REPO_ROOT, Settings
from app.evals import __main__ as cli
from app.evals import browser, report, runner
from app.evals.cases import Case, Checks, Expected, Turn
from app.evals.runner import CaseResult, RunResult
from app.evals.selection import select_cases
from app.pricing.overrides import PricingOverrides

EXAMPLE_OVERRIDES = REPO_ROOT / "config" / "pricing_overrides.example.yaml"


def _chat(case_id: str, category: str = "pricing", **kw: Any) -> Case:
    expected = kw.pop(
        "expected", Expected(type="quote", tour="T01", price_usd=315, deposit_usd=315)
    )
    return Case(
        id=case_id,
        category=category,
        requirement="R5",
        bucket="core",
        turns=[Turn(text="hi")],
        expected=expected,
        **kw,
    )


# Flag parsing ---------------------------------------------------------------------------


def test_run_flags_parse_with_their_defaults() -> None:
    args = cli.build_parser().parse_args(["run"])
    assert args.runs == 3
    assert (args.cases, args.case, args.tags, args.requirement) == (None, None, None, None)
    assert (args.model_default, args.model_fast, args.model_strong) == (None, None, None)
    assert args.pricing_overrides is None
    assert not args.no_judge
    assert cli.model_overrides(args) == {}


def test_model_flags_become_route_overrides() -> None:
    args = cli.build_parser().parse_args(
        ["run", "--model-fast", "vendor/small", "--model-default", "vendor/medium"]
    )
    assert cli.model_overrides(args) == {"fast": "vendor/small", "default": "vendor/medium"}
    args = cli.build_parser().parse_args(["run", "--model-strong", "vendor/large"])
    assert cli.model_overrides(args) == {"strong": "vendor/large"}


def test_case_and_tag_flags_combine() -> None:
    args = cli.build_parser().parse_args(
        [
            "run",
            "--cases",
            "S02, S13",
            "--case",
            "DEMO-DAY-MARGIN-25",
            "--case",
            "S01",
            "--tags",
            "pricing,rates",
            "--tags",
            "demo",
        ]
    )
    assert cli._ids(args) == {"S02", "S13", "DEMO-DAY-MARGIN-25", "S01"}
    assert cli._tags(args) == {"pricing", "rates", "demo"}


def test_eval_settings_carry_model_and_pricing_overrides(tmp_path: Path) -> None:
    base = Settings(_env_file=None)  # type: ignore[call-arg]
    settings = runner.eval_settings(
        tracing=False,
        models={"fast": "vendor/small", "strong": "vendor/large"},
        pricing_overrides=tmp_path / "o.yaml",
        base=base,
    )
    assert settings.model_fast == "vendor/small"
    assert settings.model_strong == "vendor/large"
    assert settings.model_default == base.model_default
    assert settings.env == "demo"
    assert settings.pricing_overrides == tmp_path / "o.yaml"
    assert settings.database_url is None
    assert settings.today == runner.BOOKING_DATE
    plain = runner.eval_settings(tracing=False, base=base)
    assert (plain.env, plain.pricing_overrides) == (base.env, None)
    with pytest.raises(ValueError, match="unknown model route"):
        runner.eval_settings(tracing=False, models={"huge": "x"}, base=base)


def test_relative_paths_fall_back_to_the_repository_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    resolved = cli.resolve_path(Path("config/pricing_overrides.example.yaml"))
    assert resolved == EXAMPLE_OVERRIDES
    (tmp_path / "local.yaml").write_text("day_tour_margin: 0.2\n", encoding="utf-8")
    assert cli.resolve_path(Path("local.yaml")) == Path("local.yaml")
    assert cli.resolve_path(tmp_path / "x.yaml") == tmp_path / "x.yaml"


# Case selection -------------------------------------------------------------------------


def test_tags_match_explicit_tags_or_the_category() -> None:
    cases = [
        _chat("A-1", "pricing"),
        _chat("B-1", "rates", tags=["Import"]),
        _chat("C-1", "safety"),
    ]
    assert [c.id for c in select_cases(cases, tags={"pricing"}).run] == ["A-1"]
    assert [c.id for c in select_cases(cases, tags={"import", "safety"}).run] == ["B-1", "C-1"]
    assert [c.id for c in select_cases(cases, ids={"C-1", "A-1"}).run] == ["A-1", "C-1"]
    assert select_cases(cases, ids={"A-1"}, tags={"rates"}).run == []
    with pytest.raises(ValueError, match="unknown case ids: NOPE"):
        select_cases(cases, ids={"A-1", "NOPE"})


def test_planned_cases_are_listed_not_run() -> None:
    planned = Case(
        id="P-1",
        category="bonus",
        requirement="BONUS",
        bucket="bonus",
        mode="pytest",
        status="planned",
    )
    selection = select_cases([planned, _chat("A-1")])
    assert selection.planned == ["P-1"]
    assert [c.id for c in selection.run] == ["A-1"]


def test_demo_case_runs_only_with_its_overrides() -> None:
    demo = _chat(
        "DEMO-1",
        pricing_overrides={"day_tour_margin": "0.25"},
        expected=Expected(type="quote", tour="T01", price_usd=295, deposit_usd=295),
    )
    baseline = _chat("S02")
    behaviour = _chat("B-1", "safety", expected=Expected(type="behaviour", behaviour="polite"))
    cases = [demo, baseline, behaviour]

    plain = select_cases(cases)
    assert [c.id for c in plain.run] == ["S02", "B-1"]
    assert "day_tour_margin=0.25" in plain.skipped["DEMO-1"]

    active = PricingOverrides(day_tour_margin="0.250")  # type: ignore[arg-type]
    demo_run = select_cases(cases, overrides=active)
    assert [c.id for c in demo_run.run] == ["DEMO-1", "B-1"]
    assert "baseline price" in demo_run.skipped["S02"]

    other = PricingOverrides(rounding_step_usd="10")  # type: ignore[arg-type]
    assert [c.id for c in select_cases(cases, overrides=other).run] == ["B-1"]


def test_a_case_with_invalid_overrides_is_refused() -> None:
    with pytest.raises(ValueError, match="invalid pricing_overrides"):
        _chat("BAD-1", pricing_overrides={"day_tour_margin": "2"})
    with pytest.raises(ValueError, match="only a chat case"):
        Case(
            id="BAD-2",
            category="t",
            requirement="R5",
            bucket="core",
            mode="pytest",
            pytest=["tests/x.py::test_y"],
            pricing_overrides={"day_tour_margin": "0.2"},
        )


# run, end to end with the runners replaced ----------------------------------------------


class Captured:
    def __init__(self) -> None:
        self.settings: Settings | None = None
        self.chat: list[str] = []
        self.tests: list[str] = []
        self.report: dict[str, Any] = {}
        self.planned: list[str] = []


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> Captured:
    got = Captured()
    real_eval_settings = runner.eval_settings

    def fake_settings(**kw: Any) -> Settings:
        base = Settings(_env_file=None, openrouter_api_key=SecretStr("unused-test-key"))  # type: ignore[call-arg]
        return real_eval_settings(base=base, **kw)

    def fake_chat(
        cases: list[Case], *, runs: int, settings: Settings, use_judge: bool, **_: Any
    ) -> list[CaseResult]:
        got.settings = settings
        got.chat = [c.id for c in cases]
        return [
            CaseResult(
                c,
                [
                    RunResult(c.id, n, True, None, None, "", [], turn_ms=[1200.0])
                    for n in range(1, runs + 1)
                ],
            )
            for c in cases
        ]

    def fake_tests(cases: list[Case], **_: Any) -> list[CaseResult]:
        got.tests = [c.id for c in cases]
        return []

    def fake_write(data: dict[str, Any], planned: list[str], out: Path) -> tuple[Path, Path]:
        got.report, got.planned = data, planned
        return out / "eval.json", out / "eval.md"

    monkeypatch.setattr(runner, "eval_settings", fake_settings)
    monkeypatch.setattr(runner, "run_chat_cases", fake_chat)
    monkeypatch.setattr(runner, "run_pytest_cases", fake_tests)
    monkeypatch.setattr(browser, "run_browser_cases", lambda cases, **_: [])
    monkeypatch.setattr(report, "write_report", fake_write)
    return got


@pytest.mark.dataset
def test_run_hands_model_overrides_to_the_app_and_records_them(captured: Captured) -> None:
    code = cli.main(
        [
            "run",
            "--cases",
            "S02",
            "--runs",
            "1",
            "--no-judge",
            "--model-fast",
            "vendor/small",
            "--model-default",
            "vendor/medium",
        ]
    )
    assert code == 0
    assert captured.chat == ["S02"]
    assert captured.settings is not None
    assert captured.settings.model_fast == "vendor/small"
    assert captured.settings.model_default == "vendor/medium"
    meta = captured.report["meta"]
    assert meta["model_overrides"] == {"fast": "vendor/small", "default": "vendor/medium"}
    assert meta["models"]["fast"] == "vendor/small"
    assert meta["pricing_overrides"] is None
    assert "DEMO-DAY-MARGIN-25" not in captured.report["skipped"]  # not selected at all


@pytest.mark.dataset
def test_baseline_run_skips_the_demo_case(captured: Captured) -> None:
    assert cli.main(["run", "--tags", "pricing", "--runs", "1", "--no-judge"]) == 0
    assert "DEMO-DAY-MARGIN-25" not in captured.chat
    assert "S02" in captured.chat
    assert "PRICE-GOLDEN" in captured.tests
    assert "DEMO-DAY-MARGIN-25" in captured.report["skipped"]
    assert captured.settings is not None
    assert captured.settings.pricing_overrides is None
    assert captured.settings.env != "demo"


@pytest.mark.dataset
def test_pricing_overrides_run_the_demo_case_in_the_demo_environment(captured: Captured) -> None:
    code = cli.main(
        [
            "run",
            "--tags",
            "pricing",
            "--case",
            "DEMO-DAY-MARGIN-25",
            "--runs",
            "1",
            "--no-judge",
            "--pricing-overrides",
            "config/pricing_overrides.example.yaml",
        ]
    )
    assert code == 0
    assert captured.chat == ["DEMO-DAY-MARGIN-25"]
    assert captured.settings is not None
    assert captured.settings.env == "demo"
    assert captured.settings.pricing_overrides == EXAMPLE_OVERRIDES
    meta = captured.report["meta"]
    assert meta["env"] == "demo"
    assert meta["pricing_overrides"] == {
        "file": "config/pricing_overrides.example.yaml",
        "changed": {"day_tour_margin": "0.25"},
    }
    md = report.to_markdown(captured.report, captured.planned)
    assert "Demo pricing overrides active" in md
    assert "day_tour_margin = 0.25" in md


@pytest.mark.dataset
def test_overrides_under_tags_skip_baseline_prices(captured: Captured) -> None:
    code = cli.main(
        [
            "run",
            "--tags",
            "pricing",
            "--runs",
            "1",
            "--no-judge",
            "--pricing-overrides",
            str(EXAMPLE_OVERRIDES),
        ]
    )
    assert code == 0
    assert "DEMO-DAY-MARGIN-25" in captured.chat
    assert "S02" not in captured.chat
    assert "baseline price" in captured.report["skipped"]["S02"]


@pytest.mark.dataset
def test_bad_overrides_or_unknown_cases_stop_before_running(
    captured: Captured, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("day_tour_margin: 0.2\nday_tour_margin: 0.3\n", encoding="utf-8")
    assert cli.main(["run", "--pricing-overrides", str(bad)]) == 2
    assert "duplicate key" in capsys.readouterr().err
    assert cli.main(["run", "--case", "NO-SUCH-CASE"]) == 2
    assert "unknown case ids: NO-SUCH-CASE" in capsys.readouterr().err
    assert captured.settings is None  # nothing ran


# labels and calibrate -------------------------------------------------------------------


def _report_file(path: Path, case_id: str) -> Path:
    data = {
        "meta": {"rubric_sha": "abc123def456"},
        "cases": [
            {
                "id": case_id,
                "runs": [
                    {"run": 1, "transcript": "t", "judge": {"verdict": "pass", "reason": "ok"}}
                ],
            }
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_labels_accepts_several_reports(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first = _report_file(tmp_path / "eval-1.json", "C1")
    second = _report_file(tmp_path / "eval-2.json", "C2")
    out = tmp_path / "labels.jsonl"
    assert cli.main(["labels", str(first), str(second), "--out", str(out)]) == 0
    rows = [json.loads(line) for line in out.read_text("utf-8").splitlines()]
    assert [(r["case_id"], r["report"]) for r in rows] == [
        ("C1", "eval-1.json"),
        ("C2", "eval-2.json"),
    ]
    assert capsys.readouterr().out.count("rows added") == 2


def test_documented_calibrate_command_takes_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: `calibrate evals/labels.jsonl reports/eval-*.json` was refused."""
    first = _report_file(tmp_path / "eval-1.json", "C1")
    second = _report_file(tmp_path / "eval-2.json", "C2")
    labels = tmp_path / "labels.jsonl"
    cli.main(["labels", str(first), str(second), "--out", str(labels)])
    rows = [json.loads(line) for line in labels.read_text("utf-8").splitlines()]
    rows[0]["human_label"], rows[1]["human_label"] = "pass", "fail"
    labels.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    capsys.readouterr()

    assert cli.main(["calibrate", str(labels), str(first), str(second)]) == 0
    both = capsys.readouterr().out
    assert "Labelled rows: 2 of 2 (usable 2)" in both
    assert "Agreement: 1/2 (50%)" in both

    assert cli.main(["calibrate", str(labels), str(first)]) == 0
    one = capsys.readouterr().out
    assert "Labelled rows: 1 of 1 (usable 1)" in one
    assert "Agreement: 1/1 (100%)" in one

    assert cli.main(["calibrate", str(labels)]) == 0  # no reports: every row
    assert "Labelled rows: 2 of 2" in capsys.readouterr().out

    assert cli.main(["calibrate", str(labels), str(tmp_path / "eval-9.json")]) == 0
    assert "No rows in" in capsys.readouterr().out


def test_unchanged_checks_default() -> None:
    """A case without checks keeps the empty default (guards the new optional fields)."""
    case = _chat("A-1")
    assert case.checks == Checks()
    assert case.tags == []
    assert case.pricing_overrides is None
    assert case.needs_overrides is None
