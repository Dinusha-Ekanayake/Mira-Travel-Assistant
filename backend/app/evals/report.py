"""Report: JSON for tools and Markdown for people, written to ``reports/``."""

from __future__ import annotations

import hashlib
import json
import math
import statistics
import subprocess
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import REPO_ROOT, Settings
from app.evals.runner import BOOKING_DATE, CaseResult
from app.llm.usage import UsageRecord

REQUIREMENTS = ["R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "CHECKOUT", "GUARD", "BONUS"]


def _git(*args: str) -> str:
    try:
        return subprocess.run(  # noqa: S603 - fixed git arguments
            ["git", *args],  # noqa: S607 - git on PATH, as for any developer tool
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _dataset_hash(settings: Settings) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in settings.dataset_root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(settings.dataset_root).as_posix().encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


def _tariff() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((REPO_ROOT / "evals" / "tariff.json").read_text("utf-8"))
    return data


def _cost(records: list[UsageRecord], rates: dict[str, dict[str, float]]) -> float:
    total = 0.0
    for r in records:
        rate = rates.get(r.model)
        if rate:
            total += r.input_tokens / 1e6 * rate["input"] + r.output_tokens / 1e6 * rate["output"]
    return total


def _usage_table(
    records: list[UsageRecord], rates: dict[str, dict[str, float]]
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[UsageRecord]] = defaultdict(list)
    for r in records:
        groups[(r.call, r.model)].append(r)
    rows = []
    for (call, model), rs in sorted(groups.items()):
        latencies = sorted(r.latency_ms for r in rs)
        # Nearest-rank percentile: the smallest value with at least 95% of calls at or below
        # it. int(0.95 * n) was one rank too high (with 20 calls it reported the maximum).
        p95 = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)]
        rows.append(
            {
                "call": call,
                "model": model,
                "calls": len(rs),
                "failures": sum(r.outcome != "ok" for r in rs),
                "input_tokens": sum(r.input_tokens for r in rs),
                "output_tokens": sum(r.output_tokens for r in rs),
                "est_usd": round(_cost(rs, rates), 4),
                "p50_ms": int(statistics.median(latencies)),
                "p95_ms": p95,
            }
        )
    return rows


def build_report(
    results: list[CaseResult], settings: Settings, *, runs: int, judge_used: bool
) -> dict[str, Any]:
    tariff = _tariff()
    rates = tariff["usd_per_mtok"]
    all_runs = [r for cr in results for r in cr.runs]
    usage = [u for r in all_runs for u in r.usage]
    agent_usage = [u for u in usage if u.call != "judge"]
    judge_usage = [u for u in usage if u.call == "judge"]

    by_req: dict[str, dict[str, Any]] = {}
    for req in REQUIREMENTS:
        crs = [cr for cr in results if cr.case.requirement == req]
        if not crs:
            continue
        rs = [r for cr in crs for r in cr.runs]
        by_req[req] = {
            "cases": len(crs),
            "cases_pass_all_runs": sum(cr.passed_all for cr in crs),
            "runs": len(rs),
            "runs_passed": sum(r.passed for r in rs),
        }

    quote_runs = [r for r in all_runs if r.checks and r.checks.quote_correct is not None]
    handoff_runs = [r for r in all_runs if r.checks and r.checks.handoff_correct is not None]
    from app.evals.cases import Case  # noqa: F401 - type context for readers

    return {
        "meta": {
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": _git("rev-parse", "--short", "HEAD"),
            "working_tree_clean": _git("status", "--porcelain") == "",
            "dataset_hash": _dataset_hash(settings),
            "booking_date": BOOKING_DATE.isoformat(),
            "models": {
                "default": settings.model_default,
                "fast": settings.model_fast,
                "strong (judge)": settings.model_strong,
            },
            "provider": tariff.get("provider"),
            "tariff_date": tariff["date"],
            "runs_per_chat_case": runs,
            "judge": judge_used,
            "rubric_sha": hashlib.sha256(
                (REPO_ROOT / "evals" / "rubric.md").read_bytes()
            ).hexdigest()[:12],
            "tracing": settings.tracing_enabled,
        },
        "totals": {
            "unique_cases": len(results),
            "total_runs": len(all_runs),
            "cases_pass_all_runs": sum(cr.passed_all for cr in results),
            "unstable_cases": [cr.case.id for cr in results if not cr.stable],
            # Runs that failed for an infrastructure reason (provider error, judge outage),
            # reported separately so they are never mistaken for Mira's behaviour.
            "runs_with_infrastructure_errors": sum(
                any(f.startswith(("judge error", "run failed")) for f in r.failures)
                for r in all_runs
            ),
        },
        "by_requirement": by_req,
        "by_bucket": {
            b: {
                "cases": sum(cr.case.bucket == b for cr in results),
                "cases_pass_all_runs": sum(cr.case.bucket == b and cr.passed_all for cr in results),
            }
            for b in ("seed", "core", "extended", "checkout", "bonus")
        },
        "pricing": {
            "quote_runs": len(quote_runs),
            "quote_runs_correct": sum(
                bool(r.checks and r.checks.quote_correct) for r in quote_runs
            ),
            "runs_with_invented_price": sum(
                bool(r.checks and r.checks.invented_price) for r in all_runs
            ),
            "handoff_runs": len(handoff_runs),
            "handoff_runs_correct": sum(
                bool(r.checks and r.checks.handoff_correct) for r in handoff_runs
            ),
        },
        "spend": {
            "agent_est_usd": round(_cost(agent_usage, rates), 4),
            "judge_est_usd": round(_cost(judge_usage, rates), 4),
            "by_route": _usage_table(usage, rates),
        },
        "cases": [
            {
                "id": cr.case.id,
                "requirement": cr.case.requirement,
                "bucket": cr.case.bucket,
                "mode": cr.case.mode,
                "passed_all_runs": cr.passed_all,
                "runs": [
                    {
                        "run": r.run,
                        "passed": r.passed,
                        "failures": r.failures,
                        "judge": None
                        if r.judge is None
                        else {"verdict": r.judge.verdict, "reason": r.judge.reason},
                        "trace_urls": r.trace_urls,
                        "transcript": r.transcript,
                    }
                    for r in cr.runs
                ],
            }
            for cr in results
        ],
    }


def _row(*cells: object) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"


def to_markdown(report: dict[str, Any], planned: list[str]) -> str:
    m, t, p, s = report["meta"], report["totals"], report["pricing"], report["spend"]
    lines = [
        "# Mira evaluation report",
        "",
        f"- Generated {m['generated_at']} at commit `{m['commit']}`"
        + ("" if m["working_tree_clean"] else " (working tree had uncommitted changes)"),
        f"- Dataset hash `{m['dataset_hash']}`, booking date {m['booking_date']}",
        f"- Models via {m['provider']}: " + ", ".join(f"{k} `{v}`" for k, v in m["models"].items()),
        f"- {m['runs_per_chat_case']} independent runs per chat case; "
        f"judge {'on' if m['judge'] else 'off'} (rubric `{m['rubric_sha']}`); "
        f"tracing {'on' if m['tracing'] else 'off'}",
        "",
        "## Headline",
        "",
        f"- Unique cases: **{t['unique_cases']}**, total runs: **{t['total_runs']}**",
        f"- Cases passing every run: **{_pct(t['cases_pass_all_runs'], t['unique_cases'])}**",
        f"- Quote accuracy: **{_pct(p['quote_runs_correct'], p['quote_runs'])}** of quote runs",
        f"- Runs with an invented price: **{p['runs_with_invented_price']}**",
        "- Correct missing-rate hand-offs: "
        f"**{_pct(p['handoff_runs_correct'], p['handoff_runs'])}**",
        f"- Unstable cases (mixed results across runs): {', '.join(t['unstable_cases']) or 'none'}",
        f"- Runs with infrastructure errors (provider or judge outage): "
        f"**{t['runs_with_infrastructure_errors']}**",
        f"- Estimated spend: agent ${s['agent_est_usd']:.4f}, judge ${s['judge_est_usd']:.4f}"
        f" (tariff {m['tariff_date']})",
        "",
        "## By requirement",
        "",
        "| Requirement | Cases passing all runs | Runs passed |",
        "|---|---|---|",
    ]
    for req, row in report["by_requirement"].items():
        lines.append(
            _row(
                req,
                _pct(row["cases_pass_all_runs"], row["cases"]),
                _pct(row["runs_passed"], row["runs"]),
            )
        )
    lines += [
        "",
        "## Model usage by route",
        "",
        "| Call | Model | Calls | Failures | Input tok | Output tok | Est. USD | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in s["by_route"]:
        lines.append(
            _row(
                row["call"],
                f"`{row['model']}`",
                row["calls"],
                row["failures"],
                row["input_tokens"],
                row["output_tokens"],
                f"{row['est_usd']:.4f}",
                row["p50_ms"],
                row["p95_ms"],
            )
        )
    lines += [
        "",
        "## Cases",
        "",
        "| Case | Req | Bucket | Result | Notes |",
        "|---|---|---|---|---|",
    ]
    for c in report["cases"]:
        passed = sum(r["passed"] for r in c["runs"])
        notes = "; ".join(sorted({f for r in c["runs"] for f in r["failures"]}))[:300].replace(
            "|", "/"
        )
        lines.append(
            _row(c["id"], c["requirement"], c["bucket"], f"{passed}/{len(c['runs'])}", notes)
        )
    if planned:
        lines += ["", "## Planned, not yet run", "", ", ".join(planned)]
    return "\n".join(lines) + "\n"


def write_report(report: dict[str, Any], planned: list[str], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = report["meta"]["generated_at"].replace(":", "").replace("-", "")[:15]
    json_path = out_dir / f"eval-{stamp}.json"
    md_path = out_dir / f"eval-{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(to_markdown(report, planned), encoding="utf-8")
    return json_path, md_path
