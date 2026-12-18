"""Report: JSON for tools and Markdown for people, written to ``reports/``."""

from __future__ import annotations

import hashlib
import json
import math
import os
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
# Complete requests that should go straight to a quote (the quick-booker route).
QUICK_BOOKER_CASES = ("DISC-QUICK-COMPLETE", "S02")
ONE_MINUTE_MS = 60_000


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(  # noqa: S603 - fixed git arguments
            ["git", *args],  # noqa: S607 - git on PATH, as for any developer tool
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _source_state() -> tuple[str, bool | None]:
    """(commit, working tree clean). The Docker image has no .git, so ``make eval``
    passes MIRA_GIT_COMMIT and MIRA_GIT_CLEAN from the host; those win when set."""
    commit = os.environ.get("MIRA_GIT_COMMIT", "").strip() or _git("rev-parse", "--short", "HEAD")
    clean_env = os.environ.get("MIRA_GIT_CLEAN", "").strip().lower()
    clean: bool | None
    if clean_env in {"true", "false"}:
        clean = clean_env == "true"
    else:
        status = _git("status", "--porcelain")
        clean = None if status is None else status == ""
    return commit or "unknown", clean


def _percentile[N: (int, float)](values: list[N], q: float) -> N:
    """Nearest rank: the smallest value with at least ``q`` of the values at or below it."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def _latency_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "count": len(values),
        "p50_ms": round(statistics.median(values)),
        "p95_ms": round(_percentile(values, 0.95)),
        "max_ms": round(max(values)),
    }


def latency_summary(results: list[CaseResult]) -> dict[str, Any]:
    """Turn latency overall and on the quick-booker route, with the under-a-minute check.

    A turn is timed from the request to the last streamed event. A quick-booker
    conversation is timed end to end (all its turns); the goal is met when the p95 of
    those conversations is under one minute.
    """
    runs = [r for cr in results for r in cr.runs if r.turn_ms]
    quick = [r for r in runs if r.case_id in QUICK_BOOKER_CASES]
    conversations = [sum(r.turn_ms) for r in quick]
    end_to_end = _latency_stats(conversations)
    return {
        "turns": _latency_stats([ms for r in runs for ms in r.turn_ms]),
        "quick_booker_cases": list(QUICK_BOOKER_CASES),
        "quick_booker_turns": _latency_stats([ms for r in quick for ms in r.turn_ms]),
        "quick_booker_conversations": end_to_end,
        "under_one_minute": None
        if end_to_end["p95_ms"] is None
        else end_to_end["p95_ms"] < ONE_MINUTE_MS,
    }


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
        # Nearest rank; int(0.95 * n) was one rank too high (with 20 calls, the maximum).
        p95 = _percentile(latencies, 0.95)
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
    results: list[CaseResult],
    settings: Settings,
    *,
    runs: int,
    judge_used: bool,
    model_overrides: dict[str, str] | None = None,
    pricing_overrides: dict[str, Any] | None = None,
    skipped: dict[str, str] | None = None,
) -> dict[str, Any]:
    """``model_overrides`` and ``pricing_overrides`` record what this run changed from the
    configured baseline; ``skipped`` maps case ids left out of this run to the reason."""
    tariff = _tariff()
    commit, clean = _source_state()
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
            "commit": commit,
            "working_tree_clean": clean,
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
            "model_overrides": dict(model_overrides or {}),
            "env": settings.env,
            "pricing_overrides": pricing_overrides,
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
        "latency": latency_summary(results),
        "skipped": dict(skipped or {}),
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
    tree = {True: "", False: " (working tree had uncommitted changes)"}.get(
        m["working_tree_clean"], " (working tree state unknown)"
    )
    lines = [
        "# Mira evaluation report",
        "",
        f"- Generated {m['generated_at']} at commit `{m['commit']}`{tree}",
        f"- Dataset hash `{m['dataset_hash']}`, booking date {m['booking_date']}",
        f"- Models via {m['provider']}: " + ", ".join(f"{k} `{v}`" for k, v in m["models"].items()),
    ]
    if m.get("model_overrides"):
        lines.append(
            "- Model overrides for this run: "
            + ", ".join(f"{k} `{v}`" for k, v in sorted(m["model_overrides"].items()))
        )
    if m.get("pricing_overrides"):
        changed = m["pricing_overrides"].get("changed", {})
        lines.append(
            f"- **Demo pricing overrides active** (`{m['pricing_overrides'].get('file')}`): "
            + ", ".join(f"{k} = {v}" for k, v in sorted(changed.items()))
            + ". Prices follow the override, not the workbook baseline."
        )
    lines += [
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
    lines += _latency_markdown(report.get("latency"))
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
    skipped = report.get("skipped") or {}
    if skipped:
        lines += ["", "## Skipped in this run", "", "| Case | Reason |", "|---|---|"]
        lines += [_row(case_id, reason) for case_id, reason in sorted(skipped.items())]
    if planned:
        lines += ["", "## Planned, not yet run", "", ", ".join(planned)]
    return "\n".join(lines) + "\n"


def _ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value / 1000:.1f} s"


def _latency_markdown(latency: dict[str, Any] | None) -> list[str]:
    if not latency:
        return []
    goal = latency["under_one_minute"]
    verdict = {True: "met", False: "**not met**"}.get(goal, "not measured (no quick-booker runs)")
    lines = [
        "",
        "## End-to-end latency",
        "",
        "| Scope | Count | p50 | p95 | Max |",
        "|---|---|---|---|---|",
    ]
    for label, key in (
        ("All turns", "turns"),
        ("Quick-booker turns", "quick_booker_turns"),
        ("Quick-booker conversations", "quick_booker_conversations"),
    ):
        row = latency[key]
        lines.append(
            _row(label, row["count"], _ms(row["p50_ms"]), _ms(row["p95_ms"]), _ms(row["max_ms"]))
        )
    lines += [
        "",
        f"Quick-booker cases: {', '.join(latency['quick_booker_cases'])}. "
        f"Under-one-minute goal (p95 of quick-booker conversations): {verdict}.",
    ]
    return lines


def write_report(report: dict[str, Any], planned: list[str], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = report["meta"]["generated_at"].replace(":", "").replace("-", "")[:15]
    json_path = out_dir / f"eval-{stamp}.json"
    md_path = out_dir / f"eval-{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(to_markdown(report, planned), encoding="utf-8")
    return json_path, md_path
