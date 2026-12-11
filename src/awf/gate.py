"""The merge gate: a pure function from a snapshot of a PR to a decision.

It fails closed. Missing, stale, incomplete or unauthorised evidence blocks the
merge. It never merges anything itself: an ELIGIBLE result means an authorised
merger may now decide, not that the change is good.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .policy import Policy
from .records import Record
from .risk import Classification, classify, proposed_tier

ELIGIBLE = "ELIGIBLE"
BLOCKED = "BLOCKED"            # evidence missing or pending; nothing to fix yet
FIX_REQUIRED = "FIX_REQUIRED"  # a check failed or a reviewer found a blocking problem


@dataclass(frozen=True)
class Snapshot:
    """Everything the gate may look at. Built from authenticated API data."""

    pr_number: int
    author: str
    commit_authors: frozenset[str]
    head_sha: str
    base_sha: str           # current tip of the target branch
    up_to_date: bool        # head contains the current base tip
    changed_files: tuple[str, ...]
    labels: tuple[str, ...]
    body: str
    records: tuple[Record, ...]
    checks: dict[str, str]  # check name -> conclusion on head ("success", "failure", "pending", ...)
    now: datetime
    policy_weakening: tuple[str, ...] = ()
    validator_tier: str | None = None
    draft: bool = False
    in_merge_queue: bool = False
    integrated_checks: dict[str, str] | None = None  # checks on the merge-queue candidate
    fetch_errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Requirement:
    id: str
    satisfied: bool
    detail: str
    fixable: bool = False  # True when the author must change something
    waived_by: str | None = None


@dataclass
class GateResult:
    decision: str
    classification: Classification
    requirements: list[Requirement] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    missing_records: list[str] = field(default_factory=list)

    @property
    def tier(self) -> str:
        return self.classification.tier


def _principals(policy: Policy, logins: frozenset[str] | set[str]) -> set[str]:
    return {policy.principal(lg) for lg in logins}


def _valid_exceptions(policy: Policy, snap: Snapshot, notes: list[str]) -> dict[str, Record]:
    """Owner exceptions at this head, unexpired, within the maximum length."""
    out: dict[str, Record] = {}
    for r in snap.records:
        if r.type != "exception":
            continue
        if not policy.may_produce(r.actor, "exception"):
            notes.append(f"ignored exception from {r.actor}: not an owner")
            continue
        if r.head_sha != snap.head_sha:
            notes.append(f"ignored exception from {r.actor}: names {r.head_sha[:12]}, not the head")
            continue
        try:
            expires = datetime.fromisoformat(r.data["expires_at"].replace("Z", "+00:00"))
        except ValueError:
            notes.append(f"ignored exception {r.data['waive']}: bad expires_at")
            continue
        if expires.tzinfo is None:
            notes.append(f"ignored exception {r.data['waive']}: expires_at needs a timezone")
            continue
        if expires <= snap.now:
            notes.append(f"ignored exception {r.data['waive']}: expired")
            continue
        if expires - r.created_at > timedelta(days=policy.max_exception_days):
            notes.append(f"ignored exception {r.data['waive']}: longer than {policy.max_exception_days} days")
            continue
        target = r.data["waive"]
        kind, _, name = target.partition(":")
        if name in policy.non_waivable or target in policy.non_waivable or (kind == "record" and name == "owner_authorization"):
            notes.append(f"ignored exception {target}: not waivable")
            continue
        out[target] = r
    return out


def evaluate(policy: Policy, snap: Snapshot) -> GateResult:
    notes: list[str] = []
    cls = classify(
        policy,
        list(snap.changed_files),
        _proposed(snap),
        validator_tier=snap.validator_tier,
        policy_weakened=bool(snap.policy_weakening),
    )
    rule = policy.tiers[cls.tier]
    reqs: list[Requirement] = []
    missing_records: list[str] = []

    if snap.fetch_errors:
        reqs.append(Requirement("evidence_complete", False, "could not read: " + "; ".join(snap.fetch_errors)))

    if snap.draft:
        reqs.append(Requirement("ready_for_review", False, "PR is a draft"))

    exceptions = _valid_exceptions(policy, snap, notes)

    # -- checks on the exact head ---------------------------------------------
    for name in rule.checks:
        key = f"check:{name}"
        concl = snap.checks.get(name)
        if concl == "success":
            reqs.append(Requirement(key, True, "success at head"))
        elif key in exceptions:
            reqs.append(Requirement(key, True, f"waived: {exceptions[key].data['risk']}", waived_by=exceptions[key].actor))
        elif concl in ("failure", "timed_out", "cancelled", "action_required", "startup_failure"):
            reqs.append(Requirement(key, False, f"{concl} at head", fixable=concl == "failure"))
        else:
            reqs.append(Requirement(key, False, "not run at head yet" if concl is None else f"{concl} at head"))

    # -- records ----------------------------------------------------------------
    author_principals = _principals(policy, {snap.author} | set(snap.commit_authors))
    needed = list(rule.records)
    if snap.policy_weakening and policy.weakening_requires_owner and "owner_authorization" not in needed:
        needed.append("owner_authorization")
        notes.append("policy weakened: " + "; ".join(snap.policy_weakening))

    blocking: list[str] = []
    for rtype in needed:
        key = f"record:{rtype}"
        ok, detail, fix = _record_requirement(policy, snap, rtype, rule.review_scope if rtype == "review" else (),
                                              rule.require_current_base, author_principals, notes, blocking)
        if not ok and key in exceptions:
            reqs.append(Requirement(key, True, f"waived: {exceptions[key].data['risk']}", waived_by=exceptions[key].actor))
            continue
        if not ok and not fix:
            missing_records.append(rtype)
        reqs.append(Requirement(key, ok, detail, fixable=fix))

    # -- open blocking findings anywhere at the head ------------------------------
    for r in snap.records:
        counts = (r.head_sha == snap.head_sha and r.type in ("design_critique", "review", "red_team")
                  and r.status == "completed" and policy.may_produce(r.actor, r.type)
                  and policy.principal(r.actor) not in author_principals)
        if counts:
            for fid in r.open_blocking():
                tag = f"{r.actor}:{fid}"
                if tag not in blocking:
                    blocking.append(tag)
    if blocking:
        reqs.append(Requirement("findings_closed", False, "open blocking findings: " + ", ".join(sorted(blocking)), fixable=True))

    # -- integration ---------------------------------------------------------------
    if snap.in_merge_queue:
        for name in rule.checks:
            concl = (snap.integrated_checks or {}).get(name)
            ok = concl == "success"
            reqs.append(Requirement(f"integrated:{name}", ok, f"{concl or 'not run'} on the integrated candidate",
                                    fixable=concl == "failure"))
    elif policy.merge_mode == "strict":
        detail = "branch contains the current base" if snap.up_to_date else "update the branch with the current base"
        reqs.append(Requirement("up_to_date", snap.up_to_date, detail, fixable=not snap.up_to_date))

    failed = [r for r in reqs if not r.satisfied]
    if not failed:
        decision = ELIGIBLE
    elif any(r.fixable for r in failed):
        decision = FIX_REQUIRED
    else:
        decision = BLOCKED
    return GateResult(decision, cls, reqs, notes, missing_records)


def _proposed(snap: Snapshot) -> str | None:
    return proposed_tier(list(snap.labels), snap.body)


def _record_requirement(
    policy: Policy,
    snap: Snapshot,
    rtype: str,
    scope_needed: tuple[str, ...],
    need_current_base: bool,
    author_principals: set[str],
    notes: list[str],
    blocking: list[str],
) -> tuple[bool, str, bool]:
    """Return (satisfied, detail, fixable) for one required record type."""
    latest: dict[str, Record] = {}  # principal -> latest eligible record at head
    stale = 0
    for r in sorted(snap.records, key=lambda r: r.created_at):
        if r.type != rtype:
            continue
        if not policy.may_produce(r.actor, rtype):
            notes.append(f"ignored {rtype} from {r.actor}: no role for it in policy")
            continue
        principal = policy.principal(r.actor)
        if rtype != "owner_authorization" and principal in author_principals:
            notes.append(f"ignored {rtype} from {r.actor}: not independent of the author")
            continue
        if r.head_sha != snap.head_sha:
            stale += 1
            continue
        if need_current_base and r.base_sha != snap.base_sha:
            notes.append(f"ignored {rtype} from {r.actor}: base {str(r.base_sha)[:12]} is not the current base")
            continue
        latest[principal] = r

    if not latest:
        detail = f"no eligible {rtype} at head"
        if stale:
            detail += f" ({stale} older verdict(s) at earlier heads are history only)"
        return False, detail, False

    passing = [r for r in latest.values() if r.counts_as_pass]
    failing = [r for r in latest.values() if r.status == "completed" and r.verdict == "changes_required"]
    for r in failing:
        for fid in r.open_blocking() or ["(changes_required)"]:
            tag = f"{r.actor}:{fid}"
            if tag not in blocking:
                blocking.append(tag)
    if failing:
        return False, f"changes required by {', '.join(sorted(r.actor for r in failing))}", True

    incomplete = [r for r in latest.values() if not r.counts_as_pass]
    if not passing:
        states = ", ".join(sorted(f"{r.actor}={r.status}/{r.verdict}" for r in incomplete))
        return False, f"no completed pass at head ({states}); incomplete is not approval", False

    if scope_needed:
        covered = set().union(*(r.scope for r in passing))
        missing = [s for s in scope_needed if s not in covered]
        if missing:
            return False, f"review scope not covered: {', '.join(missing)}", False

    who = ", ".join(sorted(r.actor for r in passing))
    return True, f"pass at head by {who}", False
