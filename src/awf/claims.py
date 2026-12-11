"""Claims: expiring coordination leases on a PR or work item. A claim is never approval.

Commands, as the first line of a new comment (authenticated author):

    /claim [<N>h] [what]   take or renew a lease (1..max_hours, default default_hours)
    /release               give it up
    /release all           owner only: clear every claim

One holder at a time. A /claim from someone else while a lease is active is rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .policy import Policy

_CLAIM = re.compile(r"^/claim(?:\s+(\d+)h)?(?:\s+(.*))?$", re.IGNORECASE)
_RELEASE = re.compile(r"^/release(\s+all)?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Comment:
    author: str
    created_at: datetime
    body: str


@dataclass(frozen=True)
class Lease:
    holder: str
    since: datetime
    expires_at: datetime
    what: str


@dataclass
class ClaimState:
    lease: Lease | None
    rejected: list[str] = field(default_factory=list)

    def active_at(self, now: datetime) -> Lease | None:
        if self.lease and self.lease.expires_at > now:
            return self.lease
        return None


def _first_line(body: str) -> str:
    for line in (body or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def evaluate(comments: list[Comment], policy: Policy) -> ClaimState:
    """Replay claim commands in time order. Deterministic for a given comment list."""
    state = ClaimState(lease=None)
    for c in sorted(comments, key=lambda c: c.created_at):
        line = _first_line(c.body)
        active = state.lease if state.lease and state.lease.expires_at > c.created_at else None
        if m := _CLAIM.match(line):
            hours = int(m.group(1)) if m.group(1) else policy.claims_default_hours
            if not 1 <= hours <= policy.claims_max_hours:
                state.rejected.append(f"{c.author}: claim of {hours}h outside 1..{policy.claims_max_hours}h")
                continue
            if active and active.holder != c.author:
                state.rejected.append(f"{c.author}: {active.holder} holds the claim until {active.expires_at.isoformat()}")
                continue
            state.lease = Lease(c.author, c.created_at, c.created_at + timedelta(hours=hours), (m.group(2) or "").strip())
        elif m := _RELEASE.match(line):
            if m.group(1):
                if c.author in policy.owners:
                    state.lease = None
                else:
                    state.rejected.append(f"{c.author}: only an owner may /release all")
            elif active and active.holder == c.author:
                state.lease = None
            elif active:
                state.rejected.append(f"{c.author}: cannot release {active.holder}'s claim")
    return state


def check(comments: list[Comment], policy: Policy, login: str, now: datetime) -> tuple[int, str]:
    """Exit code for `awf claims check`: 0 free or yours, 1 held by someone else."""
    lease = evaluate(comments, policy).active_at(now)
    if lease is None:
        return 0, "no active claim"
    if lease.holder == login:
        return 0, f"you hold the claim until {lease.expires_at.isoformat()}"
    return 1, f"{lease.holder} holds the claim until {lease.expires_at.isoformat()} ({lease.what or 'no description'})"
