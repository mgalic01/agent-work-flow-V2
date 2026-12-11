"""Deterministic lifecycle states and the only transitions allowed between them.

REQUESTED -> DESIGN_READY -> IMPLEMENTING -> REVIEW_READY -> VERIFYING
-> FIX_REQUIRED | ELIGIBLE -> QUEUED -> MERGED

Agents read the state; they do not infer it from prose.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from . import gate as g


class State(StrEnum):
    REQUESTED = "REQUESTED"
    DESIGN_READY = "DESIGN_READY"
    IMPLEMENTING = "IMPLEMENTING"
    REVIEW_READY = "REVIEW_READY"
    VERIFYING = "VERIFYING"
    FIX_REQUIRED = "FIX_REQUIRED"
    ELIGIBLE = "ELIGIBLE"
    QUEUED = "QUEUED"
    MERGED = "MERGED"
    CLOSED = "CLOSED"


S = State
TRANSITIONS: dict[State, frozenset[State]] = {
    S.REQUESTED: frozenset({S.DESIGN_READY, S.CLOSED}),
    S.DESIGN_READY: frozenset({S.IMPLEMENTING, S.REQUESTED, S.CLOSED}),
    S.IMPLEMENTING: frozenset({S.REVIEW_READY, S.DESIGN_READY, S.CLOSED}),
    S.REVIEW_READY: frozenset({S.VERIFYING, S.IMPLEMENTING, S.CLOSED}),
    S.VERIFYING: frozenset({S.FIX_REQUIRED, S.ELIGIBLE, S.REVIEW_READY, S.IMPLEMENTING, S.CLOSED}),
    S.FIX_REQUIRED: frozenset({S.IMPLEMENTING, S.REVIEW_READY, S.VERIFYING, S.CLOSED}),
    # A new push or base change makes an eligible PR a new candidate again.
    S.ELIGIBLE: frozenset({S.QUEUED, S.MERGED, S.REVIEW_READY, S.VERIFYING, S.FIX_REQUIRED, S.IMPLEMENTING, S.CLOSED}),
    S.QUEUED: frozenset({S.MERGED, S.FIX_REQUIRED, S.VERIFYING, S.ELIGIBLE, S.CLOSED}),
    S.MERGED: frozenset(),
    S.CLOSED: frozenset({S.REQUESTED}),
}


class IllegalTransition(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    at: datetime
    to: State
    actor: str
    reason: str
    head_sha: str | None = None


@dataclass
class WorkItem:
    id: str
    state: State = S.REQUESTED
    history: list[Event] = field(default_factory=list)

    def move(self, to: State, actor: str, reason: str, at: datetime, head_sha: str | None = None) -> None:
        if to == self.state:
            return
        if to not in TRANSITIONS[self.state]:
            raise IllegalTransition(f"{self.id}: {self.state.value} -> {to.value} is not allowed")
        self.history.append(Event(at, to, actor, reason, head_sha))
        self.state = to


def derive_pr_state(result: g.GateResult, *, draft: bool, merged: bool, closed: bool,
                    in_queue: bool, review_requested: bool) -> State:
    """Map a gate result plus PR facts to exactly one state."""
    if merged:
        return S.MERGED
    if closed:
        return S.CLOSED
    if draft:
        return S.IMPLEMENTING
    if result.decision == g.FIX_REQUIRED:
        return S.FIX_REQUIRED
    if result.decision == g.ELIGIBLE:
        return S.QUEUED if in_queue else S.ELIGIBLE
    # BLOCKED: waiting on evidence
    any_progress = any(r.satisfied for r in result.requirements if r.id.startswith(("check:", "record:")))
    pending_checks = any(not r.satisfied and r.id.startswith("check:") for r in result.requirements)
    if review_requested or any_progress or pending_checks:
        return S.VERIFYING
    return S.REVIEW_READY
