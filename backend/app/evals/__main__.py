"""One command for the evaluation suite.

uv run python -m app.evals run                      # full suite, 3 runs per chat case
uv run python -m app.evals run --cases S02,S13 --runs 1
uv run python -m app.evals run --requirement R5 --no-judge
uv run python -m app.evals labels reports/eval-*.json   # sheet for human labels
uv run python -m app.evals calibrate evals/labels.jsonl reports/eval-*.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import REPO_ROOT
from app.evals.browser import run_browser_cases
from app.evals.calibration import calibrate, export_label_sheet
from app.evals.cases import load_cases
from app.evals.report import build_report, write_report
from app.evals.runner import eval_settings, run_chat_cases, run_pytest_cases

SEED = Path("GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/evals/eval_seed.jsonl")


def _run(args: argparse.Namespace) -> int:
    settings = eval_settings(tracing=args.tracing)
    cases = load_cases(
        settings.dataset_root / "evals" / "eval_seed.jsonl", REPO_ROOT / "evals" / "cases.jsonl"
    )
    if args.cases:
        wanted = {c.strip() for c in args.cases.split(",")}
        cases = [c for c in cases if c.id in wanted]
    if args.requirement:
        cases = [c for c in cases if c.requirement == args.requirement]
    planned = [c.id for c in cases if c.status == "planned"]
    active = [c for c in cases if c.status == "active"]
    chat = [c for c in active if c.mode == "chat"]
    tests = [c for c in active if c.mode == "pytest"]
    browser = [c for c in active if c.mode == "playwright"]
    if chat and not settings.openrouter_api_key and not settings.anthropic_api_key:
        print("No model credentials: set OPENROUTER_API_KEY in .env", file=sys.stderr)
        return 2
    print(
        f"{len(chat)} chat cases x {args.runs} runs, {len(tests)} pytest cases, "
        f"{len(browser)} browser cases"
    )
    print(f"{len(planned)} cases planned but not yet runnable")
    results = run_chat_cases(chat, runs=args.runs, settings=settings, use_judge=not args.no_judge)
    results += run_pytest_cases(tests)
    results += run_browser_cases(browser)
    report = build_report(results, settings, runs=args.runs, judge_used=not args.no_judge)
    json_path, md_path = write_report(report, planned, REPO_ROOT / "reports")
    totals = report["totals"]
    print(f"\n{totals['cases_pass_all_runs']}/{totals['unique_cases']} cases passed every run")
    print(f"report: {md_path}\n        {json_path}")
    return 0 if totals["cases_pass_all_runs"] == totals["unique_cases"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the suite and write a report")
    run.add_argument("--runs", type=int, default=3)
    run.add_argument("--cases", help="comma-separated case ids")
    run.add_argument("--requirement", help="R1..R8, CHECKOUT, GUARD or BONUS")
    run.add_argument("--no-judge", action="store_true")
    run.add_argument("--tracing", action="store_true", help="send traces to Langfuse")
    labels = sub.add_parser("labels", help="write a sheet of judged transcripts for human labels")
    labels.add_argument("report", type=Path)
    labels.add_argument("--out", type=Path, default=REPO_ROOT / "evals" / "labels.jsonl")
    cal = sub.add_parser("calibrate", help="judge agreement with human labels")
    cal.add_argument("labels", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        return _run(args)
    if args.command == "labels":
        print(export_label_sheet(args.report, args.out))
        return 0
    print(calibrate(args.labels))
    return 0


if __name__ == "__main__":
    sys.exit(main())
