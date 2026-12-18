"""One command for the evaluation suite.

uv run python -m app.evals run                      # full suite, 3 runs per chat case
uv run python -m app.evals run --cases S02,S13 --runs 1
uv run python -m app.evals run --requirement R5 --no-judge
uv run python -m app.evals run --tags pricing --no-judge
uv run python -m app.evals run --model-fast <model id> --model-default <model id>
uv run python -m app.evals run --case DEMO-DAY-MARGIN-25 \\
    --pricing-overrides config/pricing_overrides.example.yaml
uv run python -m app.evals labels reports/eval-*.json   # sheet for human labels
uv run python -m app.evals calibrate evals/labels.jsonl reports/eval-*.json
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.config import REPO_ROOT
from app.evals import browser, report, runner
from app.evals.calibration import calibrate, export_label_sheet
from app.evals.cases import load_cases
from app.evals.selection import select_cases
from app.pricing.overrides import OverridesError, PricingOverrides, load_overrides


def resolve_path(path: Path) -> Path:
    """A relative path is taken from the current directory if it exists there, else from
    the repository root (so ``config/...`` works from backend/ and in the eval image)."""
    if path.is_absolute() or path.exists():
        return path
    return REPO_ROOT / path


def model_overrides(args: argparse.Namespace) -> dict[str, str]:
    """Route -> model id for the routes given on the command line."""
    given = {
        "default": args.model_default,
        "fast": args.model_fast,
        "strong": args.model_strong,
    }
    return {route: model for route, model in given.items() if model}


def _ids(args: argparse.Namespace) -> set[str]:
    ids = {c.strip() for c in (args.cases or "").split(",") if c.strip()}
    return ids | {c.strip() for c in args.case or [] if c.strip()}


def _tags(args: argparse.Namespace) -> set[str]:
    return {t.strip() for group in args.tags or [] for t in group.split(",") if t.strip()}


def _run(args: argparse.Namespace) -> int:
    overrides: PricingOverrides | None = None
    overrides_path: Path | None = None
    if args.pricing_overrides is not None:
        overrides_path = resolve_path(args.pricing_overrides)
        try:
            # Validated before anything runs; the flag itself is the demo opt-in.
            overrides = load_overrides(overrides_path, env="demo")
        except OverridesError as exc:
            print(f"Pricing overrides refused: {exc}", file=sys.stderr)
            return 2
    models = model_overrides(args)
    settings = runner.eval_settings(
        tracing=args.tracing, models=models, pricing_overrides=overrides_path
    )
    cases = load_cases(
        settings.dataset_root / "evals" / "eval_seed.jsonl", REPO_ROOT / "evals" / "cases.jsonl"
    )
    try:
        selection = select_cases(
            cases,
            ids=_ids(args),
            tags=_tags(args),
            requirement=args.requirement,
            overrides=overrides,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    chat = [c for c in selection.run if c.mode == "chat"]
    tests = [c for c in selection.run if c.mode == "pytest"]
    browser_cases = [c for c in selection.run if c.mode == "playwright"]
    if chat and not settings.openrouter_api_key and not settings.anthropic_api_key:
        print("No model credentials: set OPENROUTER_API_KEY in .env", file=sys.stderr)
        return 2
    if overrides is not None:
        print(f"Demo pricing overrides active: {', '.join(overrides.changed_keys())}")
    for route, model in sorted(models.items()):
        print(f"Model override: {route} = {model}")
    print(
        f"{len(chat)} chat cases x {args.runs} runs, {len(tests)} pytest cases, "
        f"{len(browser_cases)} browser cases"
    )
    print(f"{len(selection.planned)} cases planned but not yet runnable")
    for case_id, reason in sorted(selection.skipped.items()):
        print(f"skipped {case_id}: {reason}")
    use_judge = not args.no_judge
    results = runner.run_chat_cases(chat, runs=args.runs, settings=settings, use_judge=use_judge)
    results += runner.run_pytest_cases(tests)
    results += browser.run_browser_cases(browser_cases)
    pricing_meta: dict[str, Any] | None = None
    if overrides is not None:
        pricing_meta = {
            "file": str(args.pricing_overrides),
            "changed": {k: str(v) for k, v in overrides.model_dump(exclude_none=True).items()},
        }
    data = report.build_report(
        results,
        settings,
        runs=args.runs,
        judge_used=use_judge,
        model_overrides=models,
        pricing_overrides=pricing_meta,
        skipped=selection.skipped,
    )
    json_path, md_path = report.write_report(data, selection.planned, REPO_ROOT / "reports")
    totals = data["totals"]
    print(f"\n{totals['cases_pass_all_runs']}/{totals['unique_cases']} cases passed every run")
    print(f"report: {md_path}\n        {json_path}")
    return 0 if totals["cases_pass_all_runs"] == totals["unique_cases"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.evals")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the suite and write a report")
    run.add_argument("--runs", type=int, default=3)
    run.add_argument("--cases", help="comma-separated case ids")
    run.add_argument(
        "--case", action="append", metavar="ID", help="one case id (repeatable; adds to --cases)"
    )
    run.add_argument(
        "--tags",
        action="append",
        metavar="TAG",
        help="only cases with any of these tags or categories (comma-separated, repeatable)",
    )
    run.add_argument("--requirement", help="R1..R8, CHECKOUT, GUARD or BONUS")
    run.add_argument("--no-judge", action="store_true")
    run.add_argument("--tracing", action="store_true", help="send traces to Langfuse")
    run.add_argument("--model-default", metavar="MODEL", help="model id for the default route")
    run.add_argument("--model-fast", metavar="MODEL", help="model id for the fast route")
    run.add_argument(
        "--model-strong", metavar="MODEL", help="model id for the strong route (the judge)"
    )
    run.add_argument(
        "--pricing-overrides",
        type=Path,
        metavar="YAML",
        help="demo only: run in the demo environment with these pricing overrides",
    )
    labels = sub.add_parser("labels", help="write a sheet of judged transcripts for human labels")
    labels.add_argument("reports", type=Path, nargs="+", metavar="report")
    labels.add_argument("--out", type=Path, default=REPO_ROOT / "evals" / "labels.jsonl")
    cal = sub.add_parser("calibrate", help="judge agreement with human labels")
    cal.add_argument("labels", type=Path)
    cal.add_argument(
        "reports",
        type=Path,
        nargs="*",
        metavar="report",
        help="only count label rows taken from these reports (default: every row)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return _run(args)
    if args.command == "labels":
        for path in args.reports:
            print(export_label_sheet(path, args.out))
        return 0
    print(calibrate(args.labels, args.reports))
    return 0


if __name__ == "__main__":
    sys.exit(main())
