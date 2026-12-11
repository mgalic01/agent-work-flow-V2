"""Deterministic orchestration: one status comment per PR, deduplicated requests.

On every relevant event the orchestrator recomputes the gate from authenticated
evidence, derives exactly one state, keeps a single status comment up to date and
asks each missing role once per head. It never merges and never relaxes a tier.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime

from .claims import ClaimState
from .failover import Route
from .gate import GateResult
from .records import ParseIssue
from .state import State

MARKER = "<!-- awf-status -->"
_STATE = re.compile(r"<!-- awf-state (\{.*?\}) -->", re.DOTALL)


@dataclass(frozen=True)
class Plan:
    body: str
    requests: list[str]          # request comments to post now
    requested: dict[str, list[str]]  # head sha -> record types already requested


def previous_requests(status_body: str | None) -> dict[str, list[str]]:
    if not status_body:
        return {}
    m = _STATE.search(status_body)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
        return {str(k): [str(x) for x in v] for k, v in data.get("requested", {}).items()}
    except (json.JSONDecodeError, AttributeError):
        return {}


def plan(result: GateResult, state: State, head_sha: str, claims: ClaimState, now: datetime,
         routes: list[Route], issues: list[ParseIssue], prev_status: str | None) -> Plan:
    requested = previous_requests(prev_status)
    already = set(requested.get(head_sha, []))
    requests: list[str] = []
    for r in routes:
        if r.record_type in already:
            continue
        if r.escalate:
            requests.append(f"**awf: escalation.** {r.reason}. Owner decision needed at `{head_sha}`.")
        else:
            who = " ".join(f"@{lg}" for lg in r.candidates)
            requests.append(
                f"**awf request: `{r.record_type}`** at head `{head_sha}` (risk {result.tier}). {who}: "
                f"please post an `awf-record` of type `{r.record_type}` naming this exact head. "
                f"Inspect independently first; other verdicts are not evidence for yours."
            )
        already.add(r.record_type)
    # keep only the current head: old heads' requests are history
    requested = {head_sha: sorted(already)}

    lease = claims.active_at(now)
    lines = [
        MARKER,
        f"## awf status: **{state.value}**",
        "",
        f"- Head: `{head_sha}`",
        f"- Risk: **{result.tier}** ({'; '.join(result.classification.reasons)})",
        f"- Gate: **{result.decision}**",
        f"- Claim: {f'{lease.holder} until {lease.expires_at.isoformat()}' if lease else 'none'}",
        "",
        "| Requirement | Met | Detail |",
        "| --- | --- | --- |",
    ]
    for q in result.requirements:
        mark = "yes" if q.satisfied else ("fix" if q.fixable else "no")
        detail = q.detail.replace("|", "\\|")
        if q.waived_by:
            detail += f" (exception by {q.waived_by})"
        lines.append(f"| `{q.id}` | {mark} | {detail} |")
    if result.notes:
        lines += ["", "<details><summary>Notes</summary>", ""] + [f"- {n}" for n in result.notes] + ["", "</details>"]
    if issues:
        lines += ["", "**Invalid records (ignored):**"] + [f"- {i.actor}: {i.message}" for i in issues[:20]]
    if claims.rejected:
        lines += ["", "**Rejected claim commands:**"] + [f"- {x}" for x in claims.rejected[-10:]]
    lines += [
        "",
        "_ELIGIBLE means an authorized merger may decide; it is not a merge. "
        "A failed, timed-out or declined review is incomplete, never approval._",
        f"<!-- awf-state {json.dumps({'requested': requested}, sort_keys=True)} -->",
    ]
    return Plan("\n".join(lines) + "\n", requests, requested)
