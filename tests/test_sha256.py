"""Regression: SHA-256 repositories use 64-character commit IDs.

The first CI run on this (SHA-256) repository showed that 40-character-only patterns
would reject every record, task and merge-queue ref.
"""

from __future__ import annotations

import json

import pytest

from awf import gate as g
from awf import records, tasks
from awf.queue import parse_queue_ref
from tests.conftest import NOW, exc_rec, rec, snap

H256 = "7dfda4ff1394f27594ce3aaeeb3c66ec2746601d31a382493490e245e2ac23be"
B256 = "fb73fd1dea328cfc67ff390b578c9534f8dc87539b238e11c384d8fe5bf75ccf"


def record(head):
    return {"awf_record": 1, "type": "review", "head_sha": head, "status": "completed", "verdict": "pass",
            "scope": ["technical"]}


@pytest.mark.parametrize("head, ok", [
    ("a" * 40, True), (H256, True),
    ("a" * 39, False), ("a" * 41, False), ("a" * 63, False), ("a" * 65, False),
    (H256.upper(), False), (H256[:40] + "g" * 24, False), ("a" * 52, False),
])
def test_record_accepts_only_full_sha1_or_sha256(head, ok):
    assert (records.validate(record(head)) == []) is ok


def test_gate_end_to_end_with_sha256_ids(policy):
    body = "```awf-record\n" + json.dumps(dict(record(H256), base_sha=B256)) + "\n```"
    parsed = records.parse_comment(body, "rev-a[bot]", NOW)
    assert parsed.issues == []
    s = snap(head_sha=H256, base_sha=B256, records=parsed.records)
    assert g.evaluate(policy, s).decision == g.ELIGIBLE
    # a SHA-1-length prefix of the same head is a different (stale) commit, never a match
    stale = rec("rev-a[bot]", head=H256[:40])
    assert g.evaluate(policy, snap(head_sha=H256, base_sha=B256, records=[stale])).decision == g.BLOCKED


def test_r3_current_base_with_sha256(policy):
    recs = [rec("rev-a[bot]", "design_critique", head=H256, base=B256), rec("rev-b[bot]", head=H256, base=B256),
            rec("red[bot]", "red_team", head=H256, base=B256), rec("mgalic01", "owner_authorization", head=H256, base=B256)]
    assert g.evaluate(policy, snap(head_sha=H256, base_sha=B256, labels=("risk:R3",), records=recs)).decision == g.ELIGIBLE


def test_exception_with_sha256(policy):
    s = snap(head_sha=H256, records=[rec("rev-a[bot]", head=H256), exc_rec("check:awf-fast", head=H256)], checks={})
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


def test_queue_ref_with_sha256():
    q = parse_queue_ref(f"refs/heads/gh-readonly-queue/main/pr-12-{H256}")
    assert q is not None and q.pr_head_sha == H256 and q.pr_number == 12
    assert parse_queue_ref(f"gh-readonly-queue/main/pr-12-{H256[:50]}") is None


def test_task_file_with_sha256():
    text = "```awf-task\n" + json.dumps({"sha": H256, "commands": ["true"], "outputs": [], "goal": "g",
                                         "stop_conditions": "s"}) + "\n```"
    assert tasks.parse_task(text).sha == H256
    with pytest.raises(tasks.TaskError, match="40 or 64"):
        tasks.parse_task(text.replace(H256, H256[:50]))
