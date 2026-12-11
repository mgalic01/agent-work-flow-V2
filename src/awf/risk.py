"""Risk classification: the writer proposes, deterministic policy decides.

Rules (policy page 3):
- no proposal means the policy's default tier (ambiguous defaults upward);
- touching a protected path raises the tier to that path's minimum;
- an independent validator may raise the tier, never lower it;
- a policy change that weakens a requirement is at least R2.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .policy import Policy, max_tier, path_matches, tier_rank

_TIER_LABEL = re.compile(r"^risk:(R[0-3])$")
_TIER_BODY = re.compile(r"(?im)^\s*risk(?:[ _-]?class)?\s*:\s*(R[0-3])\b")


@dataclass(frozen=True)
class Classification:
    tier: str
    proposed: str | None
    reasons: tuple[str, ...] = field(default_factory=tuple)


def proposed_tier(labels: list[str], body: str | None) -> str | None:
    """Read the writer's proposal from a `risk:Rn` label or a `Risk: Rn` line.

    Two different proposals are ambiguous: the higher one wins.
    """
    found = [m.group(1) for lab in labels if (m := _TIER_LABEL.match(lab))]
    if body:
        found += _TIER_BODY.findall(body)
    if not found:
        return None
    return max_tier(*found)


def classify(
    policy: Policy,
    changed_paths: list[str],
    proposed: str | None,
    validator_tier: str | None = None,
    policy_weakened: bool = False,
) -> Classification:
    reasons: list[str] = []
    if proposed is None:
        tier = policy.default_tier
        reasons.append(f"no proposed tier: default {tier}")
    else:
        tier_rank(proposed)
        tier = proposed
        reasons.append(f"proposed {proposed}")

    if not changed_paths:
        # An empty or unknown diff is ambiguous, not trivial.
        floor = policy.default_tier
        if tier_rank(floor) > tier_rank(tier):
            reasons.append(f"changed files unknown: raised to {floor}")
            tier = floor

    for path in changed_paths:
        for pattern, minimum in policy.protected_paths:
            if path_matches(pattern, path) and tier_rank(minimum) > tier_rank(tier):
                reasons.append(f"{path} matches protected {pattern}: raised to {minimum}")
                tier = minimum

    if validator_tier is not None and tier_rank(validator_tier) > tier_rank(tier):
        reasons.append(f"validator raised to {validator_tier}")
        tier = validator_tier

    if policy_weakened and tier_rank(tier) < tier_rank("R2"):
        reasons.append("policy weakened: raised to R2")
        tier = "R2"

    return Classification(tier=tier, proposed=proposed, reasons=tuple(reasons))
