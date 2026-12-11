"""Load and validate the operating policy, and detect policy changes that weaken it."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

TIERS = ("R0", "R1", "R2", "R3")
RECORD_TYPES = (
    "design_critique",
    "review",
    "red_team",
    "owner_authorization",
    "exception",
    "release_authorization",
    "task_report",
)


class PolicyError(ValueError):
    """The policy file is missing, malformed or internally inconsistent."""


def tier_rank(tier: str) -> int:
    if tier not in TIERS:
        raise PolicyError(f"unknown risk tier {tier!r}")
    return TIERS.index(tier)


def max_tier(*tiers: str) -> str:
    return max(tiers, key=tier_rank)


@dataclass(frozen=True)
class TierRule:
    name: str
    checks: tuple[str, ...]
    records: tuple[str, ...]
    review_scope: tuple[str, ...]
    require_current_base: bool


@dataclass(frozen=True)
class Actor:
    login: str
    principal: str
    roles: frozenset[str]


@dataclass(frozen=True)
class Policy:
    version: int
    owners: frozenset[str]
    actors: dict[str, Actor]
    roles: frozenset[str]
    tiers: dict[str, TierRule]
    default_tier: str
    record_roles: dict[str, frozenset[str]]
    protected_paths: tuple[tuple[str, str], ...]
    weakening_requires_owner: bool
    non_waivable: frozenset[str]
    max_exception_days: int
    claims_default_hours: int
    claims_max_hours: int
    merge_mode: str
    base_branch: str
    release: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    # -- actors ---------------------------------------------------------------
    def actor(self, login: str) -> Actor:
        """Return the actor for a login. Unknown logins get no roles."""
        if login in self.actors:
            return self.actors[login]
        roles = frozenset({"product_owner"}) if login in self.owners else frozenset()
        return Actor(login=login, principal=login, roles=roles)

    def principal(self, login: str) -> str:
        return self.actor(login).principal

    def may_produce(self, login: str, record_type: str) -> bool:
        allowed = self.record_roles.get(record_type, frozenset())
        return bool(self.actor(login).roles & allowed)

    def logins_with_role(self, role: str) -> list[str]:
        out = [a.login for a in self.actors.values() if role in a.roles]
        if role == "product_owner":
            out += [o for o in sorted(self.owners) if o not in out]
        return sorted(out)


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise PolicyError(msg)


def parse_policy(data: dict[str, Any]) -> Policy:
    _require(isinstance(data, dict), "policy must be a mapping")
    _require(data.get("version") == 1, "policy version must be 1")

    roles = frozenset(data.get("roles") or [])
    _require(bool(roles), "policy must list roles")

    actors_cfg = data.get("actors") or {}
    owners = frozenset(actors_cfg.get("owners") or [])
    _require(bool(owners), "policy must name at least one owner")
    actors: dict[str, Actor] = {}
    for login, cfg in (actors_cfg.get("members") or {}).items():
        cfg = cfg or {}
        member_roles = frozenset(cfg.get("roles") or [])
        unknown = member_roles - roles
        _require(not unknown, f"actor {login} has unknown roles {sorted(unknown)}")
        if login in owners:
            member_roles |= {"product_owner"}
        actors[login] = Actor(login=login, principal=str(cfg.get("principal") or login), roles=member_roles)
    for owner in owners:
        actors.setdefault(owner, Actor(owner, owner, frozenset({"product_owner"})))

    tiers: dict[str, TierRule] = {}
    raw_tiers = data.get("tiers") or {}
    for t in TIERS:
        _require(t in raw_tiers, f"policy must define tier {t}")
        cfg = raw_tiers[t] or {}
        recs = tuple(cfg.get("records") or [])
        for r in recs:
            _require(r in RECORD_TYPES, f"tier {t} requires unknown record type {r!r}")
        tiers[t] = TierRule(
            name=str(cfg.get("name", t)),
            checks=tuple(cfg.get("checks") or []),
            records=recs,
            review_scope=tuple(cfg.get("review_scope") or []),
            require_current_base=bool(cfg.get("require_current_base", False)),
        )
    # Each tier must require at least everything the tier below requires.
    for lower, higher in itertools.pairwise(TIERS):
        lo, hi = tiers[lower], tiers[higher]
        _require(set(lo.checks) <= set(hi.checks), f"{higher} must include {lower}'s checks")
        _require(set(lo.records) <= set(hi.records), f"{higher} must include {lower}'s records")
        _require(set(lo.review_scope) <= set(hi.review_scope), f"{higher} must include {lower}'s review scope")

    default_tier = str(data.get("default_tier", "R2"))
    tier_rank(default_tier)

    record_roles = {k: frozenset(v or []) for k, v in (data.get("record_roles") or {}).items()}
    for rtype in RECORD_TYPES:
        _require(rtype in record_roles, f"record_roles must cover {rtype}")
        unknown = record_roles[rtype] - roles
        _require(not unknown, f"record type {rtype} names unknown roles {sorted(unknown)}")

    protected = []
    for item in data.get("protected_paths") or []:
        _require("pattern" in item and "min_tier" in item, "protected_paths entries need pattern and min_tier")
        tier_rank(item["min_tier"])
        protected.append((str(item["pattern"]), str(item["min_tier"])))

    claims = data.get("claims") or {}
    merge = data.get("merge") or {}
    mode = str(merge.get("mode", "strict"))
    _require(mode in ("strict", "queue"), "merge.mode must be strict or queue")
    max_days = int(data.get("max_exception_days", 7))
    _require(max_days >= 1, "max_exception_days must be at least 1")

    return Policy(
        version=1,
        owners=owners,
        actors=actors,
        roles=roles,
        tiers=tiers,
        default_tier=default_tier,
        record_roles=record_roles,
        protected_paths=tuple(protected),
        weakening_requires_owner=bool(data.get("weakening_requires_owner", True)),
        non_waivable=frozenset(data.get("non_waivable") or []),
        max_exception_days=max_days,
        claims_default_hours=int(claims.get("default_hours", 24)),
        claims_max_hours=int(claims.get("max_hours", 24)),
        merge_mode=mode,
        base_branch=str(merge.get("base_branch", "main")),
        release=dict(data.get("release") or {}),
        raw=data,
    )


def load_policy_text(text: str) -> Policy:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:  # pragma: no cover - message passthrough
        raise PolicyError(f"policy is not valid YAML: {exc}") from exc
    return parse_policy(data)


def load_policy(path: str | Path = "policy/policy.yaml") -> Policy:
    p = Path(path)
    if not p.is_file():
        raise PolicyError(f"policy file not found: {p}")
    return load_policy_text(p.read_text(encoding="utf-8"))


# -- path matching --------------------------------------------------------------
@lru_cache(maxsize=512)
def _glob_regex(pattern: str) -> re.Pattern[str]:
    i, out = 0, []
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def path_matches(pattern: str, path: str) -> bool:
    return bool(_glob_regex(pattern).match(path.lstrip("/")))


# -- weakening detection ----------------------------------------------------------
def weakening_changes(old: Policy, new: Policy) -> list[str]:
    """List every way `new` requires less than `old`. Empty means not weaker."""
    out: list[str] = []
    for t in TIERS:
        o, n = old.tiers[t], new.tiers[t]
        for c in sorted(set(o.checks) - set(n.checks)):
            out.append(f"{t} no longer requires check {c}")
        for r in sorted(set(o.records) - set(n.records)):
            out.append(f"{t} no longer requires record {r}")
        for s in sorted(set(o.review_scope) - set(n.review_scope)):
            out.append(f"{t} no longer requires review scope {s}")
        if o.require_current_base and not n.require_current_base:
            out.append(f"{t} no longer requires a current base")
    if tier_rank(new.default_tier) < tier_rank(old.default_tier):
        out.append(f"default tier lowered {old.default_tier} -> {new.default_tier}")
    old_paths = dict(old.protected_paths)
    new_paths = dict(new.protected_paths)
    for pat, tier in old_paths.items():
        if pat not in new_paths:
            out.append(f"protected path {pat} removed")
        elif tier_rank(new_paths[pat]) < tier_rank(tier):
            out.append(f"protected path {pat} lowered {tier} -> {new_paths[pat]}")
    for nw in sorted(old.non_waivable - new.non_waivable):
        out.append(f"{nw} became waivable")
    if new.max_exception_days > old.max_exception_days:
        out.append(f"exceptions may last longer ({old.max_exception_days} -> {new.max_exception_days} days)")
    if old.weakening_requires_owner and not new.weakening_requires_owner:
        out.append("weakening no longer requires the owner")
    for rtype, roles in new.record_roles.items():
        added = roles - old.record_roles.get(rtype, frozenset())
        if added:
            out.append(f"more roles may produce {rtype}: {sorted(added)}")
    for login, actor in new.actors.items():
        before = old.actors.get(login)
        gained = actor.roles - (before.roles if before else frozenset())
        if gained:
            out.append(f"{login} gains roles {sorted(gained)}")
        if before and before.principal != actor.principal:
            out.append(f"{login} changes principal {before.principal} -> {actor.principal}")
    for owner in sorted(new.owners - old.owners):
        out.append(f"new owner {owner}")
    return out
