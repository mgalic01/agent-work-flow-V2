"""Boundary and ordering tests added after mutation testing found them unpinned."""

from __future__ import annotations

from datetime import timedelta

from awf import claims
from awf import gate as g
from tests.conftest import HEAD, NOW, OLD_HEAD, exc_rec, rec, snap


def c(author, body, minutes):
    return claims.Comment(author, NOW + timedelta(minutes=minutes), body)


# -- claims ---------------------------------------------------------------------------------
def test_expired_lease_can_be_taken_by_someone_else(policy):
    st = claims.evaluate([c("alice", "/claim 1h", 0), c("bob", "/claim 1h", 61)], policy)
    assert st.lease.holder == "bob" and not st.rejected


def test_lease_expiry_boundary(policy):
    cs = [c("alice", "/claim 1h", 0)]
    assert claims.check(cs, policy, "bob", NOW + timedelta(minutes=59))[0] == 1
    assert claims.check(cs, policy, "bob", NOW + timedelta(hours=1))[0] == 0
    st = claims.evaluate([*cs, c("bob", "/claim", 60)], policy)
    assert st.lease.holder == "bob"


def test_processing_continues_after_a_rejected_command(policy):
    cs = [c("alice", "/claim 99h", 0), c("bob", "/release all", 1), c("bob", "/release", 2), c("alice", "/claim 2h", 3)]
    st = claims.evaluate(cs, policy)
    assert st.lease.holder == "alice" and len(st.rejected) == 2
    assert all(isinstance(r, str) and r for r in st.rejected)
    cs = [c("alice", "/claim", 0), c("bob", "/claim", 1), c("alice", "/release", 2), c("bob", "/claim", 3)]
    assert claims.evaluate(cs, policy).lease.holder == "bob"


def test_release_of_other_holder_rejected_and_lease_kept(policy):
    st = claims.evaluate([c("alice", "/claim", 0), c("bob", "/release", 1)], policy)
    assert st.lease.holder == "alice" and st.rejected == ["bob: cannot release alice's claim"]


# -- exceptions: order and boundaries ------------------------------------------------------
def test_invalid_exception_before_a_valid_one_does_not_hide_it(policy):
    for bad in (exc_rec("check:awf-fast", actor="rev-a[bot]"), exc_rec("check:awf-fast", head=OLD_HEAD),
                exc_rec("record:owner_authorization"), exc_rec("check:awf-fast", hours=24 * 30)):
        recs = [rec("rev-a[bot]"), bad, exc_rec("check:awf-fast")]
        assert g.evaluate(policy, snap(records=recs, checks={})).decision == g.ELIGIBLE, bad.data


def test_exception_expiry_and_length_boundaries(policy):
    at_now = exc_rec("check:awf-fast", at=NOW - timedelta(hours=24), hours=24)  # expires exactly now
    assert g.evaluate(policy, snap(records=[rec("rev-a[bot]"), at_now], checks={})).decision == g.BLOCKED
    max_len = exc_rec("check:awf-fast", at=NOW - timedelta(hours=1), hours=24 * policy.max_exception_days)
    assert g.evaluate(policy, snap(records=[rec("rev-a[bot]"), max_len], checks={})).decision == g.ELIGIBLE


# -- records: order ---------------------------------------------------------------------------
def test_ignored_records_do_not_stop_the_search(policy):
    first = [rec("stranger", at=NOW - timedelta(hours=5)), rec("alice", at=NOW - timedelta(hours=4)),
             rec("rev-a[bot]", head=OLD_HEAD, at=NOW - timedelta(hours=3)), rec("rev-a[bot]", "design_critique")]
    recs = [*first, rec("rev-b[bot]", at=NOW - timedelta(hours=1))]
    assert g.evaluate(policy, snap(records=recs)).decision == g.ELIGIBLE


def test_r3_wrong_base_before_right_base(policy):
    recs = [rec("rev-a[bot]", "design_critique"), rec("rev-b[bot]", base=OLD_HEAD, at=NOW - timedelta(hours=3)),
            rec("rev-a[bot]", at=NOW - timedelta(hours=1)), rec("red[bot]", "red_team"),
            rec("mgalic01", "owner_authorization")]
    assert g.evaluate(policy, snap(labels=("risk:R3",), records=recs)).decision == g.ELIGIBLE


# -- weakening flag, missing records, author's own findings ----------------------------------
def test_weakening_raises_tier_even_without_policy_paths(policy):
    res = g.evaluate(policy, snap(labels=("risk:R0",), changed_files=("README.md",), policy_weakening=("x",)))
    assert res.tier == "R2"


def test_missing_records_excludes_fixable_failures(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", verdict="changes_required")]))
    assert res.missing_records == []
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", status="timed_out", verdict=None)]))
    assert res.missing_records == ["review"]


def test_authors_own_review_findings_are_not_independent_evidence(policy):
    own = rec("alice", verdict="changes_required")
    res = g.evaluate(policy, snap(author="rev-a[bot]", commit_authors=frozenset({"rev-a[bot]"}),
                                  records=[rec("rev-b[bot]"), rec("rev-a-desktop", verdict="changes_required",
                                           findings=[{"id": "F-001", "severity": "blocking", "title": "t",
                                                      "disposition": "open"}]), own]))
    assert res.decision == g.ELIGIBLE


def test_waived_requirement_details(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]"), exc_rec("check:awf-fast")], checks={}))
    r = next(x for x in res.requirements if x.id == "check:awf-fast")
    assert r.satisfied and r.detail.startswith("waived:") and r.waived_by == "mgalic01"
    assert HEAD


def _exc_with(expires_at):
    from awf.records import Record
    e = exc_rec("check:awf-fast")
    return Record(e.actor, e.created_at, dict(e.data, expires_at=expires_at))


def test_malformed_or_expired_exception_before_a_valid_one(policy):
    for bad in (_exc_with("not-a-date"), _exc_with("2026-12-11T00:00:00"),
                exc_rec("check:awf-fast", at=NOW - timedelta(hours=30), hours=24)):
        recs = [bad, exc_rec("check:awf-fast"), rec("rev-a[bot]")]
        assert g.evaluate(policy, snap(records=recs, checks={})).decision == g.ELIGIBLE, bad.data["expires_at"]


def test_a_waived_record_does_not_skip_later_requirements(policy):
    recs = [exc_rec("record:design_critique"), rec("red[bot]", "red_team"), rec("mgalic01", "owner_authorization")]
    res = g.evaluate(policy, snap(labels=("risk:R3",), records=recs))
    assert res.decision == g.BLOCKED and res.missing_records == ["review"]


def test_authors_record_before_an_independent_one(policy):
    recs = [rec("alice", at=NOW - timedelta(hours=3)), rec("rev-b[bot]", at=NOW - timedelta(hours=1))]
    s = snap(author="alice", records=recs)
    policy.actors["alice"] = policy.actors["alice"].__class__("alice", "alice", frozenset({"independent_reviewer"}))
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


def test_tier_from_pr_body_line(policy):
    assert g.evaluate(policy, snap(labels=(), body="Summary\nRisk: R0\n", changed_files=("README.md",))).tier == "R0"


def test_stale_and_who_details(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", head=OLD_HEAD), rec("rev-b[bot]", head=OLD_HEAD)]))
    detail = next(r.detail for r in res.requirements if r.id == "record:review")
    assert detail == "no eligible review at head (2 older verdict(s) at earlier heads are history only)"
    res = g.evaluate(policy, snap(records=[rec("rev-b[bot]"), rec("rev-a[bot]")]))
    assert next(r.detail for r in res.requirements if r.id == "record:review") == "pass at head by rev-a[bot], rev-b[bot]"
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", verdict="changes_required")]))
    assert "rev-a[bot]:(changes_required)" in next(r.detail for r in res.requirements if r.id == "findings_closed")
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", verdict="incomplete")]))
    assert "rev-a[bot]=completed/incomplete" in next(r.detail for r in res.requirements if r.id == "record:review")
