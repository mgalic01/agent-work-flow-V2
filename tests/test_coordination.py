"""Claims, state machine, failover, merge queue, release, metrics, orchestrator."""

from __future__ import annotations

from datetime import timedelta

import pytest

from awf import claims, failover, metrics, orchestrator, release
from awf import gate as g
from awf.queue import invalidated, parse_queue_ref
from awf.records import Record
from awf.state import TRANSITIONS, IllegalTransition, State, WorkItem, derive_pr_state
from tests.conftest import HEAD, NOW, OLD_HEAD, rec, snap


def c(author, body, minutes):
    return claims.Comment(author, NOW + timedelta(minutes=minutes), body)


# -- claims ----------------------------------------------------------------------------------
def test_claim_lifecycle(policy):
    cs = [c("alice", "/claim 2h fixing F-001", 0)]
    st = claims.evaluate(cs, policy)
    assert st.lease.holder == "alice" and st.lease.what == "fixing F-001"
    assert claims.check(cs, policy, "alice", NOW + timedelta(hours=1))[0] == 0
    assert claims.check(cs, policy, "bob", NOW + timedelta(hours=1))[0] == 1
    assert claims.check(cs, policy, "bob", NOW + timedelta(hours=3))[0] == 0  # expired


def test_claim_conflicts_and_release(policy):
    cs = [c("alice", "/claim", 0), c("bob", "/claim 1h", 5), c("bob", "/release", 6), c("alice", "/release", 10),
          c("bob", "/claim 1h", 11)]
    st = claims.evaluate(cs, policy)
    assert st.lease.holder == "bob"
    assert len(st.rejected) == 2


def test_claim_hours_bounds_and_owner_override(policy):
    st = claims.evaluate([c("alice", "/claim 48h", 0)], policy)
    assert st.lease is None and st.rejected
    st = claims.evaluate([c("alice", "/claim", 0), c("bob", "/release all", 1)], policy)
    assert st.lease is not None and st.rejected
    st = claims.evaluate([c("alice", "/claim", 0), c("mgalic01", "/release all", 1)], policy)
    assert st.lease is None


def test_claim_only_first_line_counts(policy):
    st = claims.evaluate([c("alice", "hello\n/claim", 0)], policy)
    assert st.lease is None
    st = claims.evaluate([c("alice", "\n  /claim 3h  \nmore text", 0)], policy)
    assert st.lease.expires_at == NOW + timedelta(hours=3)


# -- state machine ---------------------------------------------------------------------------
def test_happy_path_transitions():
    w = WorkItem("W-1")
    for s in (State.DESIGN_READY, State.IMPLEMENTING, State.REVIEW_READY, State.VERIFYING,
              State.ELIGIBLE, State.QUEUED, State.MERGED):
        w.move(s, "orchestrator", "test", NOW, HEAD)
    assert w.state == State.MERGED and len(w.history) == 7
    w.move(State.MERGED, "x", "noop", NOW)
    assert len(w.history) == 7


def test_illegal_transitions():
    w = WorkItem("W-2")
    with pytest.raises(IllegalTransition):
        w.move(State.MERGED, "a", "skip everything", NOW)
    assert TRANSITIONS[State.MERGED] == frozenset()
    for s, targets in TRANSITIONS.items():
        assert s not in targets


def _res(decision, reqs=()):
    from awf.risk import Classification
    return g.GateResult(decision, Classification("R1", "R1"), list(reqs))


def test_derive_state():
    kw = {"draft": False, "merged": False, "closed": False, "in_queue": False, "review_requested": False}
    assert derive_pr_state(_res(g.ELIGIBLE), **{**kw, "merged": True}) == State.MERGED
    assert derive_pr_state(_res(g.ELIGIBLE), **{**kw, "closed": True}) == State.CLOSED
    assert derive_pr_state(_res(g.BLOCKED), **{**kw, "draft": True}) == State.IMPLEMENTING
    assert derive_pr_state(_res(g.FIX_REQUIRED), **kw) == State.FIX_REQUIRED
    assert derive_pr_state(_res(g.ELIGIBLE), **kw) == State.ELIGIBLE
    assert derive_pr_state(_res(g.ELIGIBLE), **{**kw, "in_queue": True}) == State.QUEUED
    assert derive_pr_state(_res(g.BLOCKED), **kw) == State.REVIEW_READY
    assert derive_pr_state(_res(g.BLOCKED, [g.Requirement("check:awf-fast", False, "pending")]), **kw) == State.VERIFYING
    assert derive_pr_state(_res(g.BLOCKED), **{**kw, "review_requested": True}) == State.VERIFYING


# -- failover --------------------------------------------------------------------------------
def test_route_excludes_author_principal_and_dedups(policy):
    r = failover.route(policy, "review", {"alice"}, [], HEAD)
    assert r.candidates == ("rev-a-desktop", "rev-b[bot]")  # one per principal
    r = failover.route(policy, "review", {"rev-a[bot]"}, [], HEAD)
    assert r.candidates == ("rev-b[bot]",)
    assert any("same principal" in s for s in r.unavailable)


def test_route_failover_after_timeout_and_escalation(policy):
    down = [rec("rev-b[bot]", status="timed_out", verdict=None)]
    r = failover.route(policy, "review", {"rev-a[bot]"}, down, HEAD)
    assert r.escalate and "stays open" in r.reason
    # an old head's failure does not make the reviewer unavailable now
    old = [rec("rev-b[bot]", status="timed_out", verdict=None, head=OLD_HEAD)]
    assert not failover.route(policy, "review", {"rev-a[bot]"}, old, HEAD).escalate
    assert failover.route(policy, "owner_authorization", {"mgalic01"}, [], HEAD).candidates == ("mgalic01",)
    r = failover.route(policy, "review", {"alice"}, [], HEAD, extra_unavailable={"rev-b[bot]"})
    assert r.candidates == ("rev-a-desktop",)


# -- merge queue -----------------------------------------------------------------------------
def test_queue_ref():
    q = parse_queue_ref(f"refs/heads/gh-readonly-queue/main/pr-42-{HEAD}")
    assert q.pr_number == 42 and q.pr_head_sha == HEAD and q.base == "main"
    assert parse_queue_ref("feature/x") is None
    assert parse_queue_ref("gh-readonly-queue/main/pr-1-abc") is None


def test_invalidation():
    assert "all review records" in invalidated(HEAD, OLD_HEAD, "b1", "b1", False)
    assert invalidated(HEAD, HEAD, "b1", "b2", False) == ["integrated checks"]
    assert len(invalidated(HEAD, HEAD, "b1", "b2", True)) == 2
    assert invalidated(HEAD, HEAD, "b1", "b1", True) == []


# -- release ---------------------------------------------------------------------------------
def rel(actor="mgalic01", commit=HEAD, version="1.0.0", **kw):
    data = {"awf_record": 1, "type": "release_authorization", "head_sha": commit, "status": "completed",
            "version": version, "commit_sha": commit, "risk_summary": "low", "rollback_plan": "redeploy 0.9",
            "observation_window_minutes": 30}
    data.update(kw)
    return Record(actor, NOW, data)


def test_release_authorization(policy):
    assert release.check_authorization(policy, [rel()], HEAD, "1.0.0").ok
    assert release.check_authorization(policy, [rel(actor="rel")], HEAD, "1.0.0").ok
    assert not release.check_authorization(policy, [], HEAD, "1.0.0").ok
    assert not release.check_authorization(policy, [rel(actor="rev-a[bot]")], HEAD, "1.0.0").ok
    assert not release.check_authorization(policy, [rel(commit=OLD_HEAD)], HEAD, "1.0.0").ok
    assert not release.check_authorization(policy, [rel(version="2.0.0")], HEAD, "1.0.0").ok
    assert not release.check_authorization(policy, [rel(rollback_plan="")], HEAD, "1.0.0").ok


def test_release_stage_commands_fail_closed(policy):
    assert release.stage_command(policy, "build") is None
    assert release.stage_command(policy, "authorization") is None
    policy.release["build_command"] = "make dist"
    assert release.stage_command(policy, "build") == "make dist"


# -- metrics ---------------------------------------------------------------------------------
def test_metrics_report():
    prs = [
        metrics.PRStats(1, "R1", NOW, NOW + timedelta(hours=4), NOW, NOW + timedelta(hours=1), 2, 10.0,
                        {"fixed": 2, "refuted": 1}, 0, 1, False),
        metrics.PRStats(2, "R2", NOW, NOW + timedelta(hours=8), NOW, NOW + timedelta(hours=3), 1, None,
                        {"fixed": 1}, 1, 0, True),
        metrics.PRStats(3, "R0", NOW, None),
    ]
    rep = metrics.report(prs)
    assert rep["merged"] == 2 and rep["median_lead_time_hours"] == 6.0
    assert rep["median_review_wait_hours"] == 2.0 and rep["findings"] == {"fixed": 3, "refuted": 1}
    assert rep["change_failure_rate"] == 0.5 and rep["ci_minutes_total"] == 10.0
    md = metrics.to_markdown(rep)
    assert "| merged | 2 |" in md and "Do not reward" in md
    empty = metrics.report([])
    assert empty["change_failure_rate"] is None and empty["ci_minutes_total"] is None


# -- orchestrator ------------------------------------------------------------------------------
def test_orchestrator_dedups_requests_per_head(policy):
    res = g.evaluate(policy, snap())
    routes = [failover.route(policy, "review", {"alice"}, [], HEAD)]
    cs = claims.evaluate([c("alice", "/claim", -10)], policy)
    p1 = orchestrator.plan(res, State.REVIEW_READY, HEAD, cs, NOW, routes, [], None)
    assert len(p1.requests) == 1 and "@rev-a-desktop" in p1.requests[0]
    assert orchestrator.MARKER in p1.body and "alice until" in p1.body
    p2 = orchestrator.plan(res, State.VERIFYING, HEAD, cs, NOW, routes, [], p1.body)
    assert p2.requests == []
    p3 = orchestrator.plan(res, State.VERIFYING, OLD_HEAD, cs, NOW, routes, [], p2.body)
    assert len(p3.requests) == 1 and list(p3.requested) == [OLD_HEAD]


def test_orchestrator_escalation_and_bad_state(policy):
    res = g.evaluate(policy, snap())
    esc = failover.Route("review", (), ("x",), "no eligible independent actor: escalate")
    p = orchestrator.plan(res, State.REVIEW_READY, HEAD, claims.ClaimState(None, ["bob: rejected"]), NOW, [esc],
                          [orchestrator_issue()], "<!-- awf-state {broken -->")
    assert "escalation" in p.requests[0]
    assert "Invalid records" in p.body and "Rejected claim" in p.body
    assert orchestrator.previous_requests(None) == {}
    assert orchestrator.previous_requests("no marker") == {}


def orchestrator_issue():
    from awf.records import ParseIssue
    return ParseIssue("mallory", "", "not valid JSON")
