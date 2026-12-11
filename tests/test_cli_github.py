"""CLI and GitHub adapter against an in-memory fake of the REST API."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from awf import cli
from awf import github as gh
from awf.records import render
from tests.conftest import BASE, HEAD, ROOT, TEST_MEMBERS

REPO = "o/r"


def policy_text(**over: Any) -> str:
    data = yaml.safe_load((ROOT / "policy" / "policy.yaml").read_text())
    data["actors"]["members"] = dict(TEST_MEMBERS)
    data.update(over)
    return yaml.safe_dump(data)


def review_body(actor_head=HEAD, verdict="pass"):
    return "Review\n" + render({"awf_record": 1, "type": "review", "head_sha": actor_head, "base_sha": BASE,
                                "status": "completed", "verdict": verdict, "scope": ["technical"]})


class FakeAPI:
    def __init__(self, *, comments=None, checks=None, files=("src/app.py",), fail=(), behind=0,
                 head_policy: str | None = None, labels=("risk:R1",)):
        self.calls: list[tuple[str, str, Any]] = []
        self.comments = comments if comments is not None else [
            {"id": 1, "user": {"login": "rev-a[bot]"}, "created_at": "2026-12-10T10:00:00Z", "body": review_body(),
             "html_url": "u"}]
        self.checks = checks if checks is not None else [
            {"name": "awf-fast", "status": "completed", "conclusion": "success", "started_at": "2026-12-10T09:00:00Z"}]
        self.files, self.fail, self.behind = files, set(fail), behind
        self.base_policy = policy_text()
        self.head_policy = head_policy or self.base_policy
        self.labels = [{"name": x} for x in labels]

    def __call__(self, method: str, path: str, body: Any = None, accept: str = "") -> Any:
        self.calls.append((method, path, body))
        key = path.split("?")[0]
        for f in self.fail:
            if f in key:
                raise gh.GitHubError(f"{method} {path}: HTTP 502")
        if method != "GET":
            return {}
        page = int(path.split("page=")[-1]) if "page=" in path else 1
        if page > 1:
            return {"check_runs": []} if "check-runs" in key else []
        if key == f"/repos/{REPO}/pulls/7":
            return {"number": 7, "user": {"login": "alice"}, "head": {"sha": HEAD}, "base": {"ref": "main", "sha": BASE},
                    "labels": self.labels, "body": "", "draft": False, "state": "open", "merged": False}
        if key == f"/repos/{REPO}/branches/main":
            return {"commit": {"sha": BASE}}
        if key.startswith(f"/repos/{REPO}/compare/"):
            return {"behind_by": self.behind}
        if key == f"/repos/{REPO}/pulls/7/files":
            return [{"filename": f} for f in self.files]
        if key == f"/repos/{REPO}/pulls/7/commits":
            return [{"author": {"login": "alice"}, "committer": {"login": "web-flow"}}]
        if key in (f"/repos/{REPO}/issues/7/comments", f"/repos/{REPO}/issues/9/comments"):
            return self.comments
        if key.endswith("/check-runs"):
            return {"check_runs": self.checks}
        if key == f"/repos/{REPO}/contents/policy/policy.yaml":
            return self.head_policy if f"ref={HEAD}" in path else self.base_policy
        if key == f"/repos/{REPO}/issues/7/labels":
            return self.labels
        if key == f"/repos/{REPO}/pulls":
            return []
        raise AssertionError(f"unexpected GET {path}")


@pytest.fixture
def api(monkeypatch):
    holder: dict[str, FakeAPI] = {}

    def install(**kw):
        fake = FakeAPI(**kw)
        holder["api"] = fake
        monkeypatch.setattr(gh.Client, "_req", lambda self, m, p, body=None, accept="": fake(m, p, body, accept))
        return fake
    return install


@pytest.fixture(autouse=True)
def in_repo(monkeypatch, tmp_path):
    (tmp_path / "policy").mkdir()
    (tmp_path / "policy" / "policy.yaml").write_text(policy_text())
    monkeypatch.chdir(tmp_path)


def run(capsys, *argv) -> tuple[int, str]:
    rc = cli.main(list(argv))
    return rc, capsys.readouterr().out


def test_gate_eligible_and_apply(api, capsys):
    fake = api()
    rc, out = run(capsys, "gate", "--repo", REPO, "--pr", "7", "--apply", "--exit-code")
    data = json.loads(out)
    assert rc == 0 and data["decision"] == "ELIGIBLE" and data["state"] == "ELIGIBLE"
    posts = [(m, p, b) for m, p, b in fake.calls if m != "GET"]
    assert any(p.endswith(f"/statuses/{HEAD}") and b["state"] == "success" for m, p, b in posts)
    assert any(p.endswith("/issues/7/comments") and "awf status" in b["body"] for m, p, b in posts)
    assert any(p.endswith("/issues/7/labels") and b == {"labels": ["awf-state:ELIGIBLE"]} for m, p, b in posts)


def test_gate_blocked_requests_review_once(api, capsys):
    fake = api(comments=[])
    rc, out = run(capsys, "gate", "--repo", REPO, "--pr", "7", "--apply", "--exit-code")
    assert rc == 1 and json.loads(out)["decision"] == "BLOCKED"
    requests = [b for m, p, b in fake.calls if m == "POST" and "awf request" in str(b)]
    assert len(requests) == 1
    status = next(b["body"] for m, p, b in fake.calls if m == "POST" and "awf-status" in str(b))
    # second run sees its own status comment and does not ask again
    fake2 = api(comments=[{"id": 5, "user": {"login": "github-actions[bot]"}, "created_at": "2026-12-10T10:00:00Z",
                           "body": status}], labels=("risk:R1", "awf-state:REVIEW_READY"))
    _, out2 = run(capsys, "gate", "--repo", REPO, "--pr", "7", "--apply")
    assert not [b for m, p, b in fake2.calls if m == "POST" and "awf request" in str(b)]
    assert any(m == "PATCH" and p.endswith("/comments/5") for m, p, b in fake2.calls)
    assert json.loads(out2)["state"] == "VERIFYING"
    assert any(m == "DELETE" and "awf-state%3AREVIEW_READY" in p for m, p, b in fake2.calls)


def test_forged_status_comment_is_ignored(api, capsys):
    forged = "<!-- awf-status -->\n<!-- awf-state {\"requested\": {\"" + HEAD + "\": [\"review\"]}} -->"
    fake = api(comments=[{"id": 6, "user": {"login": "mallory"}, "created_at": "2026-12-10T10:00:00Z", "body": forged}])
    run(capsys, "gate", "--repo", REPO, "--pr", "7", "--apply")
    assert [b for m, p, b in fake.calls if m == "POST" and "awf request" in str(b)]


def test_gate_fails_closed_on_api_errors(api, capsys):
    api(fail=("/comments",))
    rc, out = run(capsys, "gate", "--repo", REPO, "--pr", "7", "--exit-code")
    data = json.loads(out)
    assert rc == 1 and data["decision"] == "BLOCKED"
    assert any(r["id"] == "evidence_complete" for r in data["requirements"])


def test_gate_policy_comes_from_base_and_weakening_detected(api, capsys):
    weaker = yaml.safe_load(policy_text())
    weaker["tiers"]["R1"]["records"] = []
    api(files=("policy/policy.yaml",), head_policy=yaml.safe_dump(weaker))
    rc, out = run(capsys, "gate", "--repo", REPO, "--pr", "7", "--exit-code")
    data = json.loads(out)
    assert rc == 1 and data["tier"] == "R2"
    assert any("policy weakened" in n for n in data["notes"])


def test_gate_broken_head_policy_counts_as_weakening(api, capsys):
    api(files=("policy/policy.yaml",), head_policy="version: 9\n")
    _, out = run(capsys, "gate", "--repo", REPO, "--pr", "7")
    assert any("does not load" in n for n in json.loads(out)["notes"])


def test_gate_merge_queue(api, capsys):
    fake = api()
    rc, out = run(capsys, "gate", "--repo", REPO, "--queue-ref", f"gh-readonly-queue/main/pr-7-{HEAD}",
                  "--queue-sha", "e" * 40, "--apply", "--exit-code")
    assert rc == 0 and json.loads(out)["state"] == "QUEUED"
    assert any(p.endswith("/statuses/" + "e" * 40) for m, p, b in fake.calls if m == "POST")
    rc, _ = run(capsys, "gate", "--repo", REPO, "--queue-ref", f"gh-readonly-queue/main/pr-7-{'f' * 40}", "--queue-sha", "e" * 40)
    assert rc == 1
    assert run(capsys, "gate", "--repo", REPO, "--queue-ref", "bad", "--queue-sha", "e" * 40)[0] == 2
    assert run(capsys, "gate", "--repo", REPO)[0] == 2


def test_claims_command(api, capsys):
    api(comments=[{"user": {"login": "alice"}, "created_at": "2099-01-01T00:00:00Z", "body": "/claim 2h"}])
    assert run(capsys, "claims", "--repo", REPO, "--pr", "7", "--as", "alice")[0] == 0
    assert run(capsys, "claims", "--repo", REPO, "--pr", "7", "--as", "bob")[0] == 1
    api(fail=("/comments",))
    assert run(capsys, "claims", "--repo", REPO, "--pr", "7", "--as", "bob")[0] == 2


def test_release_check_command(api, capsys):
    rec = {"awf_record": 1, "type": "release_authorization", "head_sha": HEAD, "status": "completed", "version": "1.0.0",
           "commit_sha": HEAD, "risk_summary": "low", "rollback_plan": "redeploy", "observation_window_minutes": 30}
    api(comments=[{"user": {"login": "mgalic01"}, "created_at": "2026-12-10T10:00:00Z", "body": render(rec)}])
    assert run(capsys, "release-check", "--repo", REPO, "--issue", "9", "--commit", HEAD, "--version", "1.0.0")[0] == 0
    assert run(capsys, "release-check", "--repo", REPO, "--issue", "9", "--commit", HEAD, "--version", "2.0.0")[0] == 1


def test_metrics_command(api, capsys):
    api()
    rc, out = run(capsys, "metrics", "--repo", REPO, "--markdown")
    assert rc == 0 and "Engineering system metrics" in out


def test_local_commands(capsys, tmp_path):
    rc, out = run(capsys, "classify", "--proposed", "R0", "README.md", ".github/workflows/x.yml")
    assert rc == 0 and json.loads(out)["tier"] == "R2"
    assert run(capsys, "policy-check")[0] == 0
    Path("bad.yaml").write_text("version: 1\n")
    assert run(capsys, "policy-check", "bad.yaml")[0] == 1
    assert run(capsys, "policy-diff", "policy/policy.yaml", "policy/policy.yaml")[0] == 0
    weaker = yaml.safe_load(Path("policy/policy.yaml").read_text())
    weaker["max_exception_days"] = 99
    Path("weak.yaml").write_text(yaml.safe_dump(weaker))
    rc, out = run(capsys, "policy-diff", "policy/policy.yaml", "weak.yaml")
    assert rc == 1 and "WEAKENS" in out
    for t in ("review", "exception", "design_critique", "release_authorization"):
        rc, out = run(capsys, "record", t, "--head", HEAD, "--base", BASE)
        assert rc == 0 and "awf-record" in out
    rc, out = run(capsys, "record", "review", "--head", HEAD)
    Path("r.md").write_text(out)
    Path("r.json").write_text(json.dumps({"awf_record": 1}))
    Path("none.md").write_text("nothing here")
    rc, out = run(capsys, "validate", "r.md", "r.json", "none.md")
    assert rc == 1 and "r.md: ok" in out and "r.json: INVALID" in out and "no awf-record block" in out
    assert run(capsys, "release-stage", "build")[0] == 1
    assert cli.main(["--policy", "missing.yaml", "policy-diff", "missing.yaml", "x"]) == 2


def test_client_refuses_non_https():
    c = gh.Client(REPO, token="t", api="ftp://example")
    with pytest.raises(gh.GitHubError):
        c.get("/x")


def test_check_conclusions_latest_wins(api):
    api(checks=[
        {"name": "awf-fast", "status": "completed", "conclusion": "failure", "started_at": "2026-12-10T08:00:00Z"},
        {"name": "awf-fast", "status": "completed", "conclusion": "success", "started_at": "2026-12-10T09:00:00Z"},
        {"name": "awf-full", "status": "in_progress", "conclusion": None, "started_at": "2026-12-10T09:30:00Z"},
    ])
    out = gh.check_conclusions(gh.Client(REPO, token="t"), HEAD)
    assert out == {"awf-fast": "success", "awf-full": "pending"}


def test_push_while_someone_else_holds_claim(api, capsys):
    api(comments=[{"user": {"login": "bob"}, "created_at": "2099-01-01T00:00:00Z", "body": "/claim 2h"}])
    _, out = run(capsys, "gate", "--repo", REPO, "--pr", "7", "--pusher", "alice")
    assert any("pushed while bob holds the claim" in n for n in json.loads(out)["notes"])
