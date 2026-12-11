"""Merge concurrency: identify merge-queue candidates and decide what a base change voids."""

from __future__ import annotations

import re
from dataclasses import dataclass

# GitHub merge-queue branches: gh-readonly-queue/<base>/pr-<number>-<head sha> (SHA-1 or SHA-256)
_QUEUE_REF = re.compile(r"^(?:refs/heads/)?gh-readonly-queue/(?P<base>.+)/pr-(?P<pr>\d+)-(?P<sha>[0-9a-f]{64}|[0-9a-f]{40})$")


@dataclass(frozen=True)
class QueueCandidate:
    base: str
    pr_number: int
    pr_head_sha: str


def parse_queue_ref(ref: str) -> QueueCandidate | None:
    m = _QUEUE_REF.match(ref)
    if not m:
        return None
    return QueueCandidate(m.group("base"), int(m.group("pr")), m.group("sha"))


def invalidated(old_head: str, new_head: str, old_base: str, new_base: str,
                require_current_base: bool) -> list[str]:
    """What evidence a change of head or base voids. Old verdicts stay as history."""
    out = []
    if old_head != new_head:
        out += ["all checks", "all review records", "all exceptions"]
    elif old_base != new_base:
        out.append("integrated checks")
        if require_current_base:
            out.append("review records (this tier requires the current base)")
    return out
