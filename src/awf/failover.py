"""Capability-based reviewer routing and failover.

Name the capability first (a record type), then choose an eligible actor: one whose
policy roles allow it, whose principal is independent of the authors, and who has not
declined, timed out, been rate-limited or failed at this head. A different interface
to the same principal is not independent. Never relax the tier to keep work moving:
if nobody is eligible the answer is "escalate", and the PR stays open.
"""

from __future__ import annotations

from dataclasses import dataclass

from .policy import Policy
from .records import Record

UNAVAILABLE_STATUSES = frozenset({"declined", "timed_out", "rate_limited", "failed"})


@dataclass(frozen=True)
class Route:
    record_type: str
    candidates: tuple[str, ...]
    unavailable: tuple[str, ...]
    reason: str

    @property
    def escalate(self) -> bool:
        return not self.candidates


def route(policy: Policy, record_type: str, authors: set[str], records: list[Record],
          head_sha: str, extra_unavailable: set[str] | None = None) -> Route:
    roles = policy.record_roles.get(record_type, frozenset())
    author_principals = {policy.principal(a) for a in authors}
    down = set(extra_unavailable or set())
    for r in records:
        if r.type == record_type and r.head_sha == head_sha and r.status in UNAVAILABLE_STATUSES:
            down.add(r.actor)
    down_principals = {policy.principal(a) for a in down}

    logins = sorted({lg for role in roles for lg in policy.logins_with_role(role)})
    eligible, skipped = [], []
    for login in logins:
        p = policy.principal(login)
        if record_type != "owner_authorization" and p in author_principals:
            skipped.append(f"{login} (same principal as the author)")
        elif p in down_principals:
            skipped.append(f"{login} (unavailable at this head)")
        else:
            eligible.append(login)
    # One request per principal: prefer the first login of each principal.
    seen, unique = set(), []
    for lg in eligible:
        p = policy.principal(lg)
        if p not in seen:
            seen.add(p)
            unique.append(lg)
    reason = (f"route {record_type} to {', '.join(unique)}" if unique
              else f"no eligible independent actor for {record_type}: escalate to the owner; the PR stays open")
    return Route(record_type, tuple(unique), tuple(skipped), reason)
