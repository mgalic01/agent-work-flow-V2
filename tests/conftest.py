from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from awf.gate import Snapshot
from awf.policy import Policy, parse_policy
from awf.records import Record

ROOT = Path(__file__).resolve().parents[1]
HEAD = "a" * 40
OLD_HEAD = "b" * 40
BASE = "c" * 40
OLD_BASE = "d" * 40
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

TEST_MEMBERS = {
    "alice": {"principal": "alice", "roles": ["architect", "implementation_agent"]},
    "rev-a[bot]": {"principal": "vendor-a", "roles": ["independent_reviewer", "design_critic"]},
    "rev-a-desktop": {"principal": "vendor-a", "roles": ["independent_reviewer"]},
    "rev-b[bot]": {"principal": "vendor-b", "roles": ["independent_reviewer", "red_team", "design_critic"]},
    "red[bot]": {"principal": "vendor-c", "roles": ["red_team"]},
    "runner[bot]": {"principal": "runner", "roles": ["task_runner"]},
    "rel": {"principal": "rel", "roles": ["releaser"]},
}


def policy_data() -> dict[str, Any]:
    data = yaml.safe_load((ROOT / "policy" / "policy.yaml").read_text())
    data["actors"]["members"] = dict(TEST_MEMBERS)
    return data


@pytest.fixture
def pdata() -> dict[str, Any]:
    return policy_data()


@pytest.fixture
def policy() -> Policy:
    return parse_policy(policy_data())


def rec(actor: str, rtype: str = "review", head: str = HEAD, *, status: str = "completed", verdict: str | None = "pass",
        scope: list[str] | None = None, base: str | None = BASE, at: datetime | None = None, **extra: Any) -> Record:
    data: dict[str, Any] = {"awf_record": 1, "type": rtype, "head_sha": head, "status": status}
    if base:
        data["base_sha"] = base
    if verdict is not None:
        data["verdict"] = verdict
    if rtype in ("review", "red_team"):
        data["scope"] = scope if scope is not None else ["technical", "specification", "security"]
    data.update(extra)
    return Record(actor=actor, created_at=at or NOW - timedelta(hours=1), data=data)


def exc_rec(waive: str, actor: str = "mgalic01", hours: int = 24, head: str = HEAD, at: datetime | None = None) -> Record:
    created = at or NOW - timedelta(hours=1)
    return Record(actor=actor, created_at=created, data={
        "awf_record": 1, "type": "exception", "head_sha": head, "status": "completed", "waive": waive,
        "risk": "known gap", "missing_evidence": "x", "compensating_control": "manual check",
        "expires_at": (created + timedelta(hours=hours)).isoformat(),
    })


def snap(**kw: Any) -> Snapshot:
    base: dict[str, Any] = {
        "pr_number": 1, "author": "alice", "commit_authors": frozenset({"alice"}), "head_sha": HEAD,
        "base_sha": BASE, "up_to_date": True, "changed_files": ("src/app.py",), "labels": ("risk:R1",),
        "body": "", "records": (), "checks": {"awf-fast": "success", "awf-full": "success", "awf-deep": "success"},
        "now": NOW,
    }
    base.update(kw)
    if isinstance(base["records"], list):
        base["records"] = tuple(base["records"])
    return Snapshot(**base)
