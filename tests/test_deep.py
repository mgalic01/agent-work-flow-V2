"""Deep validation lane: property-based, fuzz, fault-injection and performance tests.

Fast CI runs these with few examples; the deep lane sets HYPOTHESIS_PROFILE=deep.
"""

from __future__ import annotations

import json
import os
import time
from datetime import timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from awf import claims, records
from awf import gate as g
from awf.policy import TIERS, tier_rank
from awf.risk import classify
from tests.conftest import HEAD, NOW, OLD_HEAD, policy_data, rec, snap

settings.register_profile("fast", max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("deep", max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "fast"))

from awf.policy import parse_policy  # noqa: E402

POLICY = parse_policy(policy_data())
ACTORS = ["alice", "rev-a[bot]", "rev-a-desktop", "rev-b[bot]", "red[bot]", "runner[bot]", "mgalic01", "stranger"]
PATHS = ["src/app.py", "README.md", "tests/t.py", "policy/policy.yaml", ".github/workflows/x.yml",
         "docs/CONSTITUTION.md", "src/awf/gate.py", "uv.lock", "docs/guide.md"]

record_st = st.builds(
    lambda actor, rtype, head, status, verdict, scope: rec(
        actor, rtype, head, status=status, verdict=verdict if status == "completed" else None, scope=scope),
    st.sampled_from(ACTORS),
    st.sampled_from(["review", "design_critique", "red_team", "owner_authorization"]),
    st.sampled_from([HEAD, OLD_HEAD]),
    st.sampled_from(["completed", "timed_out", "declined", "failed"]),
    st.sampled_from(["pass", "changes_required", "incomplete"]),
    st.lists(st.sampled_from(["technical", "specification", "security"]), unique=True, max_size=3),
)
snap_st = st.builds(
    lambda author, files, label, recs, fast, full, deep, up: snap(
        author=author, commit_authors=frozenset({author}), changed_files=tuple(files),
        labels=(f"risk:{label}",) if label else (), records=recs,
        checks={"awf-fast": fast, "awf-full": full, "awf-deep": deep}, up_to_date=up),
    st.sampled_from(ACTORS),
    st.lists(st.sampled_from(PATHS), max_size=4, unique=True),
    st.sampled_from([None, *TIERS]),
    st.lists(record_st, max_size=8),
    st.sampled_from(["success", "failure", "pending"]),
    st.sampled_from(["success", "failure", "pending"]),
    st.sampled_from(["success", "failure", "pending"]),
    st.booleans(),
)


# -- properties ---------------------------------------------------------------------------
@given(snap_st)
def test_eligible_implies_every_requirement_met(s):
    res = g.evaluate(POLICY, s)
    if res.decision == g.ELIGIBLE:
        assert all(r.satisfied for r in res.requirements)
        assert s.up_to_date
        for name in POLICY.tiers[res.tier].checks:
            assert s.checks[name] == "success"


@given(snap_st)
def test_eligible_needs_independent_current_head_evidence(s):
    res = g.evaluate(POLICY, s)
    if res.decision != g.ELIGIBLE:
        return
    author_p = POLICY.principal(s.author)
    for rtype in POLICY.tiers[res.tier].records:
        if rtype == "owner_authorization":
            assert any(r.type == rtype and r.actor in POLICY.owners and r.head_sha == s.head_sha and r.counts_as_pass
                       for r in s.records)
            continue
        assert any(r.type == rtype and r.head_sha == s.head_sha and r.counts_as_pass
                   and POLICY.principal(r.actor) != author_p and POLICY.may_produce(r.actor, rtype)
                   for r in s.records), rtype


@given(snap_st)
def test_records_at_old_heads_never_change_the_decision(s):
    current = tuple(r for r in s.records if r.head_sha == s.head_sha)
    stripped = g.evaluate(POLICY, snap(**{**s.__dict__, "records": current}))
    assert g.evaluate(POLICY, s).decision == stripped.decision


@given(snap_st, st.sampled_from(["comments: HTTP 502", "checks: timeout"]))
def test_fetch_errors_never_eligible(s, err):
    assert g.evaluate(POLICY, snap(**{**s.__dict__, "fetch_errors": (err,)})).decision != g.ELIGIBLE


@given(st.lists(st.sampled_from(PATHS), max_size=5), st.lists(st.sampled_from(PATHS), max_size=3),
       st.sampled_from([None, *TIERS]))
def test_classification_is_monotonic(files, extra, proposed):
    a = classify(POLICY, files, proposed).tier
    b = classify(POLICY, files + extra, proposed).tier
    assert tier_rank(b) >= tier_rank(a) or not files
    if proposed:
        assert tier_rank(a) >= tier_rank(proposed)


@given(snap_st)
def test_gate_is_deterministic(s):
    assert g.evaluate(POLICY, s).decision == g.evaluate(POLICY, s).decision


@given(st.lists(st.tuples(st.sampled_from(["alice", "bob", "mgalic01"]),
                          st.sampled_from(["/claim", "/claim 2h", "/claim 30h", "/release", "/release all", "hi"]),
                          st.integers(0, 3000)), max_size=12))
def test_claims_have_at_most_one_holder_and_ignore_order_of_input(cmds):
    cs = [claims.Comment(a, NOW + timedelta(minutes=m), b) for a, b, m in cmds]
    s1 = claims.evaluate(cs, POLICY)
    s2 = claims.evaluate(list(reversed(cs)), POLICY)
    if len({c.created_at for c in cs}) == len(cs):
        assert s1.lease == s2.lease
    if s1.lease:
        assert s1.lease.expires_at - s1.lease.since <= timedelta(hours=POLICY.claims_max_hours)


# -- fuzz ------------------------------------------------------------------------------------
@given(st.text(max_size=3000))
def test_parse_comment_never_raises_on_arbitrary_text(body):
    res = records.parse_comment(body, "x", NOW)
    assert isinstance(res.records, list)


@given(st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=20),
                    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=12), c, max_size=6),
                    max_leaves=25))
@settings(suppress_health_check=[HealthCheck.too_slow])
def test_arbitrary_json_in_a_fence_never_raises(obj):
    body = "```awf-record\n" + json.dumps(obj) + "\n```"
    res = records.parse_comment(body, "x", NOW)
    assert len(res.records) + len(res.issues) == 1


@given(st.dictionaries(st.sampled_from(["type", "head_sha", "status", "verdict", "scope", "findings", "waive",
                                        "expires_at", "awf_record", "base_sha"]),
                       st.one_of(st.text(max_size=50), st.integers(), st.lists(st.text(max_size=5), max_size=3)),
                       max_size=10))
def test_mutated_records_validate_or_are_rejected(d):
    errs = records.validate(d)
    if not errs:
        assert d["awf_record"] == 1 and len(d["head_sha"]) == 40


# -- fault injection --------------------------------------------------------------------------
@pytest.mark.deep
@pytest.mark.parametrize("failing", ["/comments", "/check-runs", "/files", "/commits", "/compare", "/branches"])
def test_snapshot_builder_fails_closed_on_each_endpoint(monkeypatch, failing):
    from awf import github as gh
    from tests.test_cli_github import REPO, FakeAPI
    fake = FakeAPI(fail=(failing,))
    monkeypatch.setattr(gh.Client, "_req", lambda self, m, p, body=None, accept="": fake(m, p, body, accept))
    s, _, _ = gh.build_snapshot(gh.Client(REPO, token="t"), POLICY, 7, now=NOW)
    assert s.fetch_errors
    assert g.evaluate(POLICY, s).decision != g.ELIGIBLE


@pytest.mark.deep
def test_unreadable_pr_raises(monkeypatch):
    from awf import github as gh
    from tests.test_cli_github import REPO, FakeAPI
    fake = FakeAPI(fail=("/pulls/7",))
    monkeypatch.setattr(gh.Client, "_req", lambda self, m, p, body=None, accept="": fake(m, p, body, accept))
    with pytest.raises(gh.GitHubError):
        gh.build_snapshot(gh.Client(REPO, token="t"), POLICY, 7, now=NOW)


# -- performance ------------------------------------------------------------------------------
@pytest.mark.deep
def test_gate_scales_to_thousands_of_records():
    recs = [rec(ACTORS[i % len(ACTORS)], "review", HEAD if i % 3 else OLD_HEAD, at=NOW - timedelta(seconds=i))
            for i in range(5000)]
    s = snap(labels=("risk:R3",), records=recs)
    t0 = time.perf_counter()
    g.evaluate(POLICY, s)
    assert time.perf_counter() - t0 < 2.0


@pytest.mark.deep
def test_claims_scale():
    cs = [claims.Comment(f"u{i % 7}", NOW + timedelta(minutes=i), "/claim 1h") for i in range(20000)]
    t0 = time.perf_counter()
    claims.evaluate(cs, POLICY)
    assert time.perf_counter() - t0 < 2.0
