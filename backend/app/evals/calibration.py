"""Judge calibration against human labels.

``labels`` writes a sheet of judged transcripts with an empty ``human_label``; a person
fills in "pass" or "fail" (never the code, never a model). ``calibrate`` then reports
agreement, Cohen's kappa, class balance and every disagreement.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


def export_label_sheet(report_path: Path, out: Path) -> str:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    existing: dict[tuple[str, int, str], dict[str, Any]] = {}
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                existing[(row["case_id"], row["run"], row["report"])] = row
    rows = list(existing.values())
    added = 0
    for case in report["cases"]:
        for run in case["runs"]:
            if run["judge"] is None:
                continue
            key = (case["id"], run["run"], report_path.name)
            if key in existing:
                continue
            rows.append(
                {
                    "case_id": case["id"],
                    "run": run["run"],
                    "report": report_path.name,
                    "rubric_sha": report["meta"]["rubric_sha"],
                    "transcript": run["transcript"],
                    "judge_verdict": run["judge"]["verdict"],
                    "judge_reason": run["judge"]["reason"],
                    "human_label": None,
                    "labeller": None,
                    "note": None,
                }
            )
            added += 1
    out.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    return f"{added} rows added to {out} ({len(rows)} total). Fill human_label with pass or fail."


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    n = len(pairs)
    if n == 0:
        return None
    observed = sum(a == b for a, b in pairs) / n
    first, second = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(first[k] * second[k] for k in set(first) | set(second)) / (n * n)
    return None if expected == 1 else (observed - expected) / (1 - expected)


def calibrate(labels_path: Path, reports: list[Path] | None = None) -> str:
    """Agreement between human labels and the judge. With ``reports``, only label rows
    taken from those report files count (matched by file name, as the sheet records it)."""
    rows = [
        json.loads(x) for x in labels_path.read_text(encoding="utf-8").splitlines() if x.strip()
    ]
    if reports:
        names = {p.name for p in reports}
        rows = [r for r in rows if r.get("report") in names]
        if not rows:
            return f"No rows in {labels_path} come from {', '.join(sorted(names))}."
    labelled = [r for r in rows if r.get("human_label") in {"pass", "fail"}]
    if not labelled:
        return f"No human labels yet in {labels_path} ({len(rows)} rows to label)."
    usable = [r for r in labelled if r["judge_verdict"] in {"pass", "fail"}]
    if not usable:
        # Every labelled row has a judge error: there is nothing to compare (and dividing
        # by zero pairs below would crash the command).
        return (
            f"Labelled rows: {len(labelled)} of {len(rows)} (usable 0): every labelled row "
            "has a judge error, so agreement cannot be measured."
        )
    pairs = [(r["human_label"], r["judge_verdict"]) for r in usable]
    agree = sum(a == b for a, b in pairs)
    kappa = cohen_kappa(pairs)
    balance = Counter(h for h, _ in pairs)
    lines = [
        f"Labelled rows: {len(labelled)} of {len(rows)} (usable {len(usable)})",
        f"Agreement: {agree}/{len(pairs)} ({100 * agree / len(pairs):.0f}%)",
        f"Cohen's kappa: {'n/a' if kappa is None else f'{kappa:.2f}'}",
        f"Human class balance: pass {balance['pass']}, fail {balance['fail']}",
        f"Rubric versions: {sorted({r['rubric_sha'] for r in usable})}",
        "Disagreements:",
    ]
    lines += [
        f"  {r['case_id']} run {r['run']}: human {r['human_label']}, judge {r['judge_verdict']}"
        f" ({r['judge_reason']})"
        for r in usable
        if r["human_label"] != r["judge_verdict"]
    ] or ["  none"]
    return "\n".join(lines)
