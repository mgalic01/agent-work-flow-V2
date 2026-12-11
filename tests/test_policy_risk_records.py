from __future__ import annotations

import copy
import json

import pytest

from awf import records
from awf.policy import PolicyError, load_policy, max_tier, parse_policy, path_matches, tier_rank, weakening_changes
from awf.risk import classify, proposed_tier
from tests.conftest import HEAD, NOW, ROOT, rec


# -- policy -------------------------------------------------------------------------------
def test_shipped_policy_loads():
    p = load_policy(ROOT / "policy" / "policy.yaml")
    assert p.owners == {"mgalic01"}
    assert p.merge_mode == "strict"
    assert "independence" in p.non_waivable


def test_missing_policy_file(tmp_path):
    with pytest.raises(PolicyError):
        load_policy(tmp_path / "nope.yaml")


@pytest.mark.parametrize("mutate, msg", [
    (lambda d: d.update(version=2), "version"),
    (lambda d: d["actors"].update(owners=[]), "owner"),
    (lambda d: d["tiers"].pop("R2"), "tier R2"),
    (lambda d: d["tiers"]["R3"].update(checks=["awf-fast"]), "R3 must include"),
    (lambda d: d["tiers"]["R1"].update(records=["bogus"]), "unknown record"),
    (lambda d: d["record_roles"].pop("review"), "record_roles"),
    (lambda d: d["record_roles"].update(review=["wizard"]), "unknown roles"),
    (lambda d: d["actors"]["members"].update(x={"roles": ["wizard"]}), "unknown roles"),
    (lambda d: d.update(merge={"mode": "yolo"}), "merge.mode"),
    (lambda d: d.update(default_tier="R9"), "unknown risk tier"),
    (lambda d: d.update(max_exception_days=0), "max_exception_days"),
    (lambda d: d["protected_paths"].append({"pattern": "x"}), "protected_paths"),
    (lambda d: d.update(roles=[]), "roles"),
])
def test_policy_validation(pdata, mutate, msg):
    mutate(pdata)
    with pytest.raises(PolicyError, match=msg):
        parse_policy(pdata)


def test_owner_gets_product_owner_role(policy):
    assert policy.may_produce("mgalic01", "owner_authorization")
    assert not policy.may_produce("rev-a[bot]", "owner_authorization")
    assert policy.actor("nobody").roles == frozenset()
    assert policy.logins_with_role("product_owner") == ["mgalic01"]


def test_tier_helpers():
    assert max_tier("R0", "R3", "R1") == "R3"
    with pytest.raises(PolicyError):
        tier_rank("R4")


@pytest.mark.parametrize("pattern, path, ok", [
    ("policy/**", "policy/policy.yaml", True),
    ("policy/**", "policy/a/b.yaml", True),
    ("policy/**", "policyx/a", False),
    ("**/*.lock", "poetry.lock", True),
    ("**/*.lock", "a/b/c.lock", True),
    ("*.md", "docs/a.md", False),
    ("docs/?.md", "docs/a.md", True),
    ("docs/CONSTITUTION.md", "/docs/CONSTITUTION.md", True),
    ("src/a+b.py", "src/a+b.py", True),
])
def test_path_matches(pattern, path, ok):
    assert path_matches(pattern, path) is ok


def test_weakening_detection(pdata):
    old = parse_policy(pdata)
    assert weakening_changes(old, old) == []
    cases = [
        lambda d: d["tiers"]["R3"].update(checks=["awf-fast", "awf-full"]),
        lambda d: [d["tiers"][t].update(records=[]) for t in ("R1", "R2", "R3")],
        lambda d: [d["tiers"][t].update(review_scope=["technical", "specification"]) for t in ("R3",)],
        lambda d: d["tiers"]["R3"].update(require_current_base=False),
        lambda d: d.update(default_tier="R1"),
        lambda d: d.update(protected_paths=d["protected_paths"][1:]),
        lambda d: d["protected_paths"][1].update(min_tier="R1"),
        lambda d: d.update(non_waivable=["independence"]),
        lambda d: d.update(max_exception_days=30),
        lambda d: d.update(weakening_requires_owner=False),
        lambda d: d["record_roles"].update(review=["independent_reviewer", "implementation_agent"]),
        lambda d: d["actors"]["members"]["alice"].update(roles=["independent_reviewer"]),
        lambda d: d["actors"]["members"]["rev-a-desktop"].update(principal="other"),
        lambda d: d["actors"].update(owners=["mgalic01", "mallory"]),
    ]
    for mutate in cases:
        d = copy.deepcopy(pdata)
        mutate(d)
        assert weakening_changes(old, parse_policy(d)), mutate


def test_strengthening_is_not_weakening(pdata):
    old = parse_policy(pdata)
    d = copy.deepcopy(pdata)
    d["tiers"]["R1"]["checks"] = ["awf-fast", "awf-full"]
    d["max_exception_days"] = 3
    d["protected_paths"].append({"pattern": "docs/**", "min_tier": "R1"})
    assert weakening_changes(old, parse_policy(d)) == []


# -- risk ----------------------------------------------------------------------------------
def test_proposed_tier_sources():
    assert proposed_tier(["risk:R1"], None) == "R1"
    assert proposed_tier([], "Summary\nRisk: R2\n") == "R2"
    assert proposed_tier(["risk:R1"], "risk class: R3") == "R3"
    assert proposed_tier(["bug"], "no risk here") is None


def test_classify_rules(policy):
    assert classify(policy, ["src/a.py"], "R0").tier == "R0"
    assert classify(policy, ["src/a.py"], None).tier == "R2"
    assert classify(policy, [], "R0").tier == "R2"
    assert classify(policy, ["docs/CONSTITUTION.md"], "R1").tier == "R3"
    assert classify(policy, ["src/a.py"], "R3").tier == "R3"
    assert classify(policy, ["src/a.py"], "R1", validator_tier="R0").tier == "R1"
    assert classify(policy, ["src/a.py"], "R0", policy_weakened=True).tier == "R2"


# -- records --------------------------------------------------------------------------------
def block(d):
    return "Some prose.\n```awf-record\n" + json.dumps(d) + "\n```\nmore"


def good(**kw):
    d = {"awf_record": 1, "type": "review", "head_sha": HEAD, "status": "completed", "verdict": "pass",
         "scope": ["technical"]}
    d.update(kw)
    return d


def test_parse_valid_and_invalid_blocks():
    body = block(good()) + "\n" + "```awf-record\n{not json\n```" + "\n" + block(good(head_sha="short"))
    res = records.parse_comment(body, "rev-a[bot]", NOW)
    assert len(res.records) == 1 and res.records[0].actor == "rev-a[bot]"
    assert len(res.issues) == 2


def test_schema_requirements():
    assert records.validate(good()) == []
    assert records.validate([]) == ["record must be a JSON object"]
    assert records.validate(good(verdict=None))  # null verdict
    d = good()
    del d["verdict"]
    assert records.validate(d)  # completed review needs a verdict
    d = good()
    del d["scope"]
    assert records.validate(d)  # completed review needs scope
    assert records.validate(good(type="exception"))  # exception fields missing
    assert records.validate(good(extra="x"))  # no unknown fields
    assert records.validate(good(blocking_findings=["F-001"], findings=[
        {"id": "F-002", "severity": "blocking", "title": "t", "disposition": "open"}]))


def test_record_too_large():
    huge = good(limitations=["x" * 70_000])
    res = records.parse_comment(block(huge), "a", NOW)
    assert res.issues and res.issues[0].message == "record too large"


def test_render_roundtrip():
    res = records.parse_comment(records.render(good()), "a", NOW)
    assert res.records[0].data == good()


def test_counts_as_pass_and_open_blocking():
    assert rec("x").counts_as_pass
    assert not rec("x", status="timed_out", verdict=None).counts_as_pass
    fixed = [{"id": "F-001", "severity": "minor", "title": "t", "disposition": "fixed"}]
    r = rec("x", blocking_findings=["F-001"], findings=fixed)
    assert r.open_blocking() == [] and r.counts_as_pass
    r = rec("x", findings=[{"id": "F-001", "severity": "blocking", "title": "t", "disposition": "unresolved"}])
    assert r.open_blocking() == ["F-001"]
    assert rec("x").scope == {"technical", "specification", "security"}
    assert rec("x").base_sha
