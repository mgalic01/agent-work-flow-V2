from __future__ import annotations

from datetime import timedelta

from awf import gate as g
from awf.records import Record
from tests.conftest import BASE, HEAD, NOW, OLD_BASE, OLD_HEAD, exc_rec, rec, snap


def req(result: g.GateResult, rid: str) -> g.Requirement:
    return next(r for r in result.requirements if r.id == rid)


def r3_records():
    return [rec("rev-a[bot]", "design_critique"), rec("rev-b[bot]", "review"),
            rec("red[bot]", "red_team"), rec("mgalic01", "owner_authorization")]


# -- tiers ------------------------------------------------------------------------------
def test_r0_needs_only_fast_check(policy):
    res = g.evaluate(policy, snap(labels=("risk:R0",), changed_files=("README.md",)))
    assert res.tier == "R0"
    assert res.decision == g.ELIGIBLE


def test_r1_without_review_is_blocked_and_asks_for_review(policy):
    res = g.evaluate(policy, snap())
    assert res.decision == g.BLOCKED
    assert res.missing_records == ["review"]


def test_r1_with_independent_pass_is_eligible(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]")]))
    assert res.decision == g.ELIGIBLE, res.requirements


def test_r2_needs_design_critique_full_ci_and_spec_scope(policy):
    s = snap(labels=("risk:R2",), records=[rec("rev-a[bot]", scope=["technical"])])
    res = g.evaluate(policy, s)
    assert set(res.missing_records) == {"design_critique", "review"}
    assert "scope not covered: specification" in req(res, "record:review").detail
    s = snap(labels=("risk:R2",), records=[rec("rev-a[bot]", scope=["technical", "specification"]),
                                           rec("rev-b[bot]", "design_critique")])
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


def test_scope_may_be_covered_by_two_reviewers(policy):
    s = snap(labels=("risk:R2",), records=[rec("rev-a[bot]", scope=["technical"]),
                                           rec("rev-b[bot]", scope=["specification"]),
                                           rec("rev-b[bot]", "design_critique")])
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


def test_r3_full_set_eligible(policy):
    s = snap(labels=("risk:R3",), records=r3_records())
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


def test_r3_requires_current_base(policy):
    recs = [rec("rev-a[bot]", "design_critique"), rec("rev-b[bot]", "review", base=OLD_BASE),
            rec("red[bot]", "red_team"), rec("mgalic01", "owner_authorization")]
    res = g.evaluate(policy, snap(labels=("risk:R3",), records=recs))
    assert res.decision == g.BLOCKED
    assert not req(res, "record:review").satisfied
    assert any("not the current base" in n for n in res.notes)


def test_no_label_defaults_upward(policy):
    res = g.evaluate(policy, snap(labels=(), records=[rec("rev-a[bot]")]))
    assert res.tier == "R2"


def test_protected_path_raises_tier(policy):
    res = g.evaluate(policy, snap(labels=("risk:R0",), changed_files=("policy/policy.yaml",)))
    assert res.tier == "R2"


# -- independence and authority ---------------------------------------------------------
def test_self_review_is_ignored(policy):
    s = snap(author="rev-a[bot]", commit_authors=frozenset({"rev-a[bot]"}), records=[rec("rev-a[bot]")])
    res = g.evaluate(policy, s)
    assert res.decision == g.BLOCKED
    assert any("not independent" in n for n in res.notes)


def test_other_interface_of_same_principal_is_not_independent(policy):
    s = snap(author="rev-a[bot]", commit_authors=frozenset({"rev-a[bot]"}), records=[rec("rev-a-desktop")])
    assert g.evaluate(policy, s).decision == g.BLOCKED


def test_commit_author_counts_as_author(policy):
    s = snap(commit_authors=frozenset({"alice", "rev-b[bot]"}), records=[rec("rev-b[bot]")])
    assert g.evaluate(policy, s).decision == g.BLOCKED


def test_unknown_actor_cannot_review_even_if_record_claims_role(policy):
    r = rec("stranger", reviewer_role="independent_reviewer")
    res = g.evaluate(policy, snap(records=[r]))
    assert res.decision == g.BLOCKED
    assert any("no role" in n for n in res.notes)


def test_red_team_only_actor_cannot_review(policy):
    assert g.evaluate(policy, snap(records=[rec("red[bot]", "review")])).decision == g.BLOCKED


def test_owner_may_authorize_own_pr(policy):
    s = snap(author="mgalic01", commit_authors=frozenset({"mgalic01"}), labels=("risk:R3",), records=r3_records())
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


# -- exact head, staleness, incomplete reviews ------------------------------------------
def test_verdict_at_old_head_is_history_only(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", head=OLD_HEAD)]))
    assert res.decision == g.BLOCKED
    assert "earlier heads are history only" in req(res, "record:review").detail


def test_timeout_and_failures_are_not_approval(policy):
    for status in ("timed_out", "rate_limited", "declined", "failed"):
        res = g.evaluate(policy, snap(records=[rec("rev-a[bot]", status=status, verdict=None)]))
        assert res.decision == g.BLOCKED, status
        assert "incomplete is not approval" in req(res, "record:review").detail


def test_incomplete_verdict_is_not_approval(policy):
    assert g.evaluate(policy, snap(records=[rec("rev-a[bot]", verdict="incomplete")])).decision == g.BLOCKED


def test_changes_required_means_fix(policy):
    r = rec("rev-a[bot]", verdict="changes_required",
            findings=[{"id": "F-001", "severity": "blocking", "title": "bug", "disposition": "open"}])
    res = g.evaluate(policy, snap(records=[r]))
    assert res.decision == g.FIX_REQUIRED
    assert "rev-a[bot]:F-001" in req(res, "findings_closed").detail


def test_latest_record_per_principal_wins(policy):
    early = rec("rev-a[bot]", verdict="changes_required", at=NOW - timedelta(hours=3))
    late = rec("rev-a[bot]", verdict="pass", at=NOW - timedelta(hours=1))
    assert g.evaluate(policy, snap(records=[late, early])).decision == g.ELIGIBLE


def test_pass_with_open_blocker_does_not_count(policy):
    r = rec("rev-a[bot]", findings=[{"id": "F-002", "severity": "blocking", "title": "x", "disposition": "open"}])
    res = g.evaluate(policy, snap(records=[r]))
    assert res.decision == g.FIX_REQUIRED


def test_refuted_blocker_is_closed(policy):
    r = rec("rev-a[bot]", findings=[{"id": "F-003", "severity": "blocking", "title": "x", "disposition": "refuted"}],
            blocking_findings=["F-003"])
    assert g.evaluate(policy, snap(records=[r])).decision == g.ELIGIBLE


def test_one_reviewer_blocking_beats_another_passing(policy):
    recs = [rec("rev-a[bot]"), rec("rev-b[bot]", verdict="changes_required")]
    assert g.evaluate(policy, snap(records=recs)).decision == g.FIX_REQUIRED


def test_red_team_blocker_blocks_r1_too(policy):
    recs = [rec("rev-a[bot]"), rec("red[bot]", "red_team", verdict="changes_required",
                                    findings=[{"id": "F-009", "severity": "blocking", "title": "x", "disposition": "open"}])]
    assert g.evaluate(policy, snap(records=recs)).decision == g.FIX_REQUIRED


# -- checks -------------------------------------------------------------------------------
def test_failed_check_needs_fix_and_pending_check_blocks(policy):
    base = [rec("rev-a[bot]")]
    assert g.evaluate(policy, snap(records=base, checks={"awf-fast": "failure"})).decision == g.FIX_REQUIRED
    assert g.evaluate(policy, snap(records=base, checks={"awf-fast": "pending"})).decision == g.BLOCKED
    assert g.evaluate(policy, snap(records=base, checks={})).decision == g.BLOCKED
    assert g.evaluate(policy, snap(records=base, checks={"awf-fast": "cancelled"})).decision == g.BLOCKED


# -- exceptions -----------------------------------------------------------------------------
def test_owner_exception_waives_a_check(policy):
    s = snap(records=[rec("rev-a[bot]"), exc_rec("check:awf-fast")], checks={})
    res = g.evaluate(policy, s)
    assert res.decision == g.ELIGIBLE
    assert req(res, "check:awf-fast").waived_by == "mgalic01"


def test_exception_rules(policy):
    cases = {
        "non-owner": exc_rec("check:awf-fast", actor="rev-a[bot]"),
        "expired": exc_rec("check:awf-fast", at=NOW - timedelta(hours=30), hours=24),
        "too long": exc_rec("check:awf-fast", hours=24 * 30),
        "other head": exc_rec("check:awf-fast", head=OLD_HEAD),
    }
    for name, e in cases.items():
        res = g.evaluate(policy, snap(records=[rec("rev-a[bot]"), e], checks={}))
        assert res.decision == g.BLOCKED, name


def test_owner_authorization_cannot_be_waived(policy):
    recs = [*r3_records()[:3], exc_rec("record:owner_authorization")]
    res = g.evaluate(policy, snap(labels=("risk:R3",), records=recs))
    assert res.decision == g.BLOCKED
    assert any("not waivable" in n for n in res.notes)


def test_exception_without_timezone_is_ignored(policy):
    e = exc_rec("check:awf-fast")
    data = dict(e.data, expires_at="2026-12-11T00:00:00")
    e2 = Record(e.actor, e.created_at, data)
    assert g.evaluate(policy, snap(records=[rec("rev-a[bot]"), e2], checks={})).decision == g.BLOCKED


def test_waived_record(policy):
    s = snap(labels=("risk:R3",), records=[*[r for r in r3_records() if r.type != "red_team"], exc_rec("record:red_team")])
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


# -- policy weakening, integration, fail-closed ------------------------------------------------
def test_policy_weakening_needs_owner(policy):
    recs = [rec("rev-a[bot]"), rec("rev-b[bot]", "design_critique")]
    s = snap(changed_files=("policy/policy.yaml",), records=recs, policy_weakening=("R1 no longer requires record review",))
    res = g.evaluate(policy, s)
    assert res.decision == g.BLOCKED and "owner_authorization" in res.missing_records
    s2 = snap(changed_files=("policy/policy.yaml",), records=[*recs, rec("mgalic01", "owner_authorization")],
              policy_weakening=("x",))
    assert g.evaluate(policy, s2).decision == g.ELIGIBLE


def test_strict_mode_requires_up_to_date(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]")], up_to_date=False))
    assert res.decision == g.FIX_REQUIRED
    assert not req(res, "up_to_date").satisfied


def test_merge_queue_checks_integrated_candidate(policy):
    s = snap(records=[rec("rev-a[bot]")], up_to_date=False, in_merge_queue=True, integrated_checks={"awf-fast": "failure"})
    assert g.evaluate(policy, s).decision == g.FIX_REQUIRED
    s = snap(records=[rec("rev-a[bot]")], up_to_date=False, in_merge_queue=True, integrated_checks={"awf-fast": "success"})
    assert g.evaluate(policy, s).decision == g.ELIGIBLE


def test_fetch_errors_fail_closed(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]")], fetch_errors=("comments: HTTP 502",)))
    assert res.decision == g.BLOCKED


def test_draft_blocks(policy):
    assert g.evaluate(policy, snap(records=[rec("rev-a[bot]")], draft=True)).decision == g.BLOCKED


def test_validator_may_raise_tier(policy):
    res = g.evaluate(policy, snap(records=[rec("rev-a[bot]")], validator_tier="R3"))
    assert res.tier == "R3" and res.decision == g.BLOCKED


def test_base_constant_used():
    assert BASE != OLD_BASE and HEAD != OLD_HEAD
