"""Release is a separate lifecycle with separate authority.

Merging is not release authorization. A release needs its own record, from an actor
with the product_owner or releaser role, naming the exact commit being released.
Stages run in order; each one fails closed when its command is not configured.
"""

from __future__ import annotations

from dataclasses import dataclass

from .policy import Policy
from .records import Record

STAGES = ("build", "staging", "authorization", "deployment", "observation", "rollback")


@dataclass(frozen=True)
class ReleaseCheck:
    ok: bool
    detail: str
    authorized_by: str | None = None


def check_authorization(policy: Policy, records: list[Record], commit_sha: str, version: str) -> ReleaseCheck:
    rtype = str(policy.release.get("require_record", "release_authorization"))
    required = list(policy.release.get("required_fields") or [])
    candidates = [r for r in records if r.type == rtype]
    if not candidates:
        return ReleaseCheck(False, f"no {rtype} record")
    problems = []
    for r in sorted(candidates, key=lambda r: r.created_at, reverse=True):
        if not policy.may_produce(r.actor, rtype):
            problems.append(f"{r.actor} may not authorize releases")
            continue
        if r.data.get("commit_sha") != commit_sha:
            problems.append(f"{r.actor}'s record names {str(r.data.get('commit_sha'))[:12]}, not {commit_sha[:12]}")
            continue
        if r.data.get("version") != version:
            problems.append(f"{r.actor}'s record names version {r.data.get('version')}, not {version}")
            continue
        missing = [f for f in required if not r.data.get(f)]
        if missing:
            problems.append(f"{r.actor}'s record lacks {', '.join(missing)}")
            continue
        return ReleaseCheck(True, f"release {version} at {commit_sha[:12]} authorized by {r.actor}", r.actor)
    return ReleaseCheck(False, "; ".join(problems))


def stage_command(policy: Policy, stage: str) -> str | None:
    key = {
        "build": "build_command",
        "staging": "deploy_staging_command",
        "deployment": "deploy_production_command",
        "observation": "health_check_command",
        "rollback": "rollback_command",
    }.get(stage)
    if key is None:
        return None
    cmd = str(policy.release.get(key) or "").strip()
    return cmd or None
