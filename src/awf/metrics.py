"""Observe the engineering system. Measures the process, never rewards agents for counts.

Input is one summary per merged or closed PR (see `PRStats`). Output is a small report:
lead time, review wait, rounds per PR, CI minutes, findings by disposition,
exceptions, owner interventions and change-failure rate (reverts / merges).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import Any


@dataclass(frozen=True)
class PRStats:
    number: int
    tier: str
    created_at: datetime
    merged_at: datetime | None
    ready_at: datetime | None = None
    first_record_at: datetime | None = None
    heads_reviewed: int = 0
    ci_minutes: float | None = None
    findings: dict[str, int] = field(default_factory=dict)  # disposition -> count
    exceptions: int = 0
    owner_interventions: int = 0
    reverted: bool = False


def _hours(a: datetime | None, b: datetime | None) -> float | None:
    if a is None or b is None:
        return None
    return round((b - a).total_seconds() / 3600, 2)


def _med(values: list[float]) -> float | None:
    return round(median(values), 2) if values else None


def report(prs: list[PRStats]) -> dict[str, Any]:
    merged = [p for p in prs if p.merged_at]
    lead = [h for p in merged if (h := _hours(p.created_at, p.merged_at)) is not None]
    wait = [h for p in prs if (h := _hours(p.ready_at, p.first_record_at)) is not None]
    rounds = [p.heads_reviewed for p in prs if p.heads_reviewed]
    findings: dict[str, int] = {}
    for p in prs:
        for k, v in p.findings.items():
            findings[k] = findings.get(k, 0) + v
    by_tier: dict[str, int] = {}
    for p in prs:
        by_tier[p.tier] = by_tier.get(p.tier, 0) + 1
    reverts = sum(1 for p in merged if p.reverted)
    return {
        "prs": len(prs),
        "merged": len(merged),
        "by_tier": dict(sorted(by_tier.items())),
        "median_lead_time_hours": _med(lead),
        "median_review_wait_hours": _med(wait),
        "median_rounds_per_pr": _med([float(r) for r in rounds]),
        "ci_minutes_total": (round(sum(p.ci_minutes for p in prs if p.ci_minutes is not None), 1)
                             if any(p.ci_minutes is not None for p in prs) else None),
        "findings": dict(sorted(findings.items())),
        "exceptions": sum(p.exceptions for p in prs),
        "owner_interventions": sum(p.owner_interventions for p in prs),
        "change_failure_rate": round(reverts / len(merged), 3) if merged else None,
        "note": "Process measures only. Do not reward agents for finding or approval counts.",
    }


def to_markdown(rep: dict[str, Any]) -> str:
    lines = ["# Engineering system metrics", "", "| Measure | Value |", "| --- | --- |"]
    for k, v in rep.items():
        if k == "note":
            continue
        lines.append(f"| {k.replace('_', ' ')} | {v if v is not None else 'n/a'} |")
    lines += ["", f"_{rep['note']}_"]
    return "\n".join(lines) + "\n"
