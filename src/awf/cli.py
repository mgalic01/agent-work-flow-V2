"""Command line: `awf <command>`. Every command is deterministic for the same inputs."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__, claims, failover, metrics, orchestrator, records, release, tasks
from . import gate as g
from .github import Client, GitHubError, build_snapshot, comments_for, ts
from .policy import Policy, PolicyError, load_policy, load_policy_text, weakening_changes
from .queue import parse_queue_ref
from .risk import classify, proposed_tier
from .state import derive_pr_state

BOT = "github-actions[bot]"


def _policy_for_pr(client: Client, base_sha: str, fallback: str) -> Policy:
    """The policy in force is the one on the target base, not the PR's proposal."""
    try:
        return load_policy_text(client.file_at("policy/policy.yaml", base_sha))
    except GitHubError:
        return load_policy(fallback)


# -- commands --------------------------------------------------------------------
def cmd_classify(a: argparse.Namespace) -> int:
    policy = load_policy(a.policy)
    files = a.files or [line.strip() for line in sys.stdin if line.strip()]
    c = classify(policy, files, a.proposed, validator_tier=a.validator)
    print(json.dumps({"tier": c.tier, "proposed": c.proposed, "reasons": list(c.reasons)}, indent=2))
    return 0


def cmd_validate(a: argparse.Namespace) -> int:
    rc = 0
    for path in a.files:
        text = Path(path).read_text(encoding="utf-8")
        try:
            data = json.loads(text)
            errs = records.validate(data)
        except json.JSONDecodeError:
            res = records.parse_comment(text, "local", datetime.now(UTC))
            errs = [i.message for i in res.issues] or ([] if res.records else ["no awf-record block found"])
        if errs:
            rc = 1
            print(f"{path}: INVALID")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"{path}: ok")
    return rc


def cmd_policy_check(a: argparse.Namespace) -> int:
    try:
        p = load_policy(a.path)
    except PolicyError as exc:
        print(f"INVALID: {exc}")
        return 1
    print(f"ok: {len(p.owners)} owner(s), {len(p.actors)} actor(s), merge mode {p.merge_mode}")
    return 0


def cmd_policy_diff(a: argparse.Namespace) -> int:
    changes = weakening_changes(load_policy(a.old), load_policy(a.new))
    if changes:
        print("WEAKENS the policy (owner authorization required):")
        for c in changes:
            print(f"  - {c}")
        return 1
    print("not weaker")
    return 0


def cmd_gate(a: argparse.Namespace) -> int:
    client = Client(a.repo)
    integrated_sha, pr_number = None, a.pr
    if a.queue_ref:
        cand = parse_queue_ref(a.queue_ref)
        if cand is None:
            print(f"not a merge-queue ref: {a.queue_ref}")
            return 2
        pr_number, integrated_sha = cand.pr_number, a.queue_sha
    pr = client.get(f"/repos/{a.repo}/pulls/{pr_number}")
    policy = _policy_for_pr(client, pr["base"]["sha"], a.policy)
    snap, issues, claim_comments = build_snapshot(client, policy, pr_number, integrated_sha=integrated_sha)
    if a.queue_ref and parse_queue_ref(a.queue_ref).pr_head_sha != snap.head_sha:  # type: ignore[union-attr]
        print("merge-queue candidate was built from an older head; failing closed")
        return 1
    result = g.evaluate(policy, snap)
    claim_state = claims.evaluate(claim_comments, policy)
    lease = claim_state.active_at(snap.now)
    if a.pusher and lease and lease.holder != a.pusher:
        result.notes.append(f"{a.pusher} pushed while {lease.holder} holds the claim; only the named writer changes the branch")
    own = [c.body for c in claim_comments if c.author == BOT and orchestrator.MARKER in c.body]
    asked = bool(orchestrator.previous_requests(own[-1] if own else None).get(snap.head_sha))
    state = derive_pr_state(result, draft=snap.draft, merged=bool(pr.get("merged")), closed=pr["state"] == "closed",
                            in_queue=snap.in_merge_queue, review_requested=asked)
    out = {
        "pr": pr_number, "head": snap.head_sha, "decision": result.decision, "state": state.value,
        "tier": result.tier, "reasons": list(result.classification.reasons),
        "requirements": [asdict(r) for r in result.requirements], "notes": result.notes,
    }
    print(json.dumps(out, indent=2))
    if a.apply:
        _apply(client, policy, snap, result, state, claim_state, issues, integrated_sha)
    if a.exit_code:
        return 0 if result.decision == g.ELIGIBLE else 1
    return 0


def _apply(client: Client, policy: Policy, snap: g.Snapshot, result: g.GateResult, state, claim_state,
           issues, integrated_sha: str | None) -> None:
    repo, n = client.repo, snap.pr_number
    gate_state = {"ELIGIBLE": "success", "FIX_REQUIRED": "failure"}.get(result.decision, "pending")
    desc = f"{result.tier} {result.decision}"[:140]
    for sha in filter(None, [snap.head_sha, integrated_sha]):
        client.post(f"/repos/{repo}/statuses/{sha}", {"state": gate_state, "context": "awf-gate", "description": desc})
    if integrated_sha:
        return
    # one status comment, written only by the workflow bot (others cannot forge its state)
    comments = comments_for(client, n)
    mine = [c for c in comments if (c.get("user") or {}).get("login") == BOT and orchestrator.MARKER in (c.get("body") or "")]
    prev = mine[-1] if mine else None
    routes = [failover.route(policy, rt, {snap.author} | set(snap.commit_authors), list(snap.records), snap.head_sha)
              for rt in result.missing_records] if result.decision == g.BLOCKED and not snap.draft else []
    p = orchestrator.plan(result, state, snap.head_sha, claim_state, snap.now, routes, issues,
                          prev["body"] if prev else None)
    if prev:
        client.patch(f"/repos/{repo}/issues/comments/{prev['id']}", {"body": p.body})
    else:
        client.post(f"/repos/{repo}/issues/{n}/comments", {"body": p.body})
    for req in p.requests:
        client.post(f"/repos/{repo}/issues/{n}/comments", {"body": req})
    # exactly one awf-state label
    current = [lab["name"] for lab in client.get(f"/repos/{repo}/issues/{n}/labels")]
    for lab in current:
        if lab.startswith("awf-state:") and lab != f"awf-state:{state.value}":
            client.delete(f"/repos/{repo}/issues/{n}/labels/{lab.replace(':', '%3A')}")
    if f"awf-state:{state.value}" not in current:
        client.post(f"/repos/{repo}/issues/{n}/labels", {"labels": [f"awf-state:{state.value}"]})


def cmd_claims(a: argparse.Namespace) -> int:
    client = Client(a.repo)
    policy = load_policy(a.policy)
    try:
        raw = comments_for(client, a.pr)
    except GitHubError as exc:
        print(f"cannot read claims: {exc}")
        return 2
    cs = [claims.Comment((c.get("user") or {}).get("login", ""), ts(c["created_at"]), c.get("body") or "") for c in raw]
    code, msg = claims.check(cs, policy, a.as_login, datetime.now(UTC))
    print(msg)
    return code


def cmd_release_check(a: argparse.Namespace) -> int:
    client = Client(a.repo)
    policy = load_policy(a.policy)
    recs: list[records.Record] = []
    for c in comments_for(client, a.issue):
        recs += records.parse_comment(c.get("body") or "", (c.get("user") or {}).get("login", ""),
                                      ts(c["created_at"])).records
    res = release.check_authorization(policy, recs, a.commit, a.version)
    print(res.detail)
    return 0 if res.ok else 1


def cmd_release_stage(a: argparse.Namespace) -> int:
    policy = load_policy(a.policy)
    cmd = release.stage_command(policy, a.stage)
    if cmd is None:
        print(f"release stage '{a.stage}' is not configured in policy/policy.yaml; failing closed")
        return 1
    print(cmd)
    return 0


def cmd_metrics(a: argparse.Namespace) -> int:
    client = Client(a.repo)
    policy = load_policy(a.policy)
    since = datetime.now(UTC) - timedelta(days=a.days)
    prs = [p for p in client.paged(f"/repos/{a.repo}/pulls?state=closed&sort=updated&direction=desc", limit=500)
           if ts(p["updated_at"]) >= since]
    reverted = set()
    for p in prs:
        if p["title"].lower().startswith("revert"):
            reverted |= {int(x) for x in re.findall(r"#(\d+)", (p.get("body") or "") + p["title"])}
    stats = []
    for p in prs:
        recs: list[records.Record] = []
        for c in comments_for(client, p["number"]):
            recs += records.parse_comment(c.get("body") or "", (c.get("user") or {}).get("login", ""),
                                          ts(c["created_at"])).records
        files = [f["filename"] for f in client.paged(f"/repos/{a.repo}/pulls/{p['number']}/files")]
        tier = classify(policy, files, proposed_tier([lab["name"] for lab in p.get("labels", [])], p.get("body"))).tier
        findings: dict[str, int] = {}
        for r in recs:
            for f in r.data.get("findings") or []:
                findings[f["disposition"]] = findings.get(f["disposition"], 0) + 1
        evidence = [r for r in recs if r.type in ("design_critique", "review", "red_team")]
        stats.append(metrics.PRStats(
            number=p["number"], tier=tier, created_at=ts(p["created_at"]),
            merged_at=ts(p["merged_at"]) if p.get("merged_at") else None,
            ready_at=ts(p["created_at"]),
            first_record_at=min((r.created_at for r in evidence), default=None),
            heads_reviewed=len({r.head_sha for r in evidence}),
            findings=findings,
            exceptions=sum(1 for r in recs if r.type == "exception"),
            owner_interventions=sum(1 for r in recs if r.actor in policy.owners),
            reverted=p["number"] in reverted,
        ))
    rep = metrics.report(stats)
    print(metrics.to_markdown(rep) if a.markdown else json.dumps(rep, indent=2))
    return 0


def cmd_record(a: argparse.Namespace) -> int:
    """Print a record skeleton to fill in and post."""
    data: dict = {"awf_record": 1, "type": a.type, "head_sha": a.head, "status": "completed"}
    if a.base:
        data["base_sha"] = a.base
    if a.type in ("design_critique", "review", "red_team", "owner_authorization", "task_report"):
        data["verdict"] = a.verdict
    if a.type in ("review", "red_team"):
        data.update({"scope": a.scope or ["technical"], "findings": [], "evidence": [], "commands": [],
                     "limitations": [], "next_action": "merger_decision" if a.verdict == "pass" else "writer_fix",
                     "independent_first_pass": True})
    if a.type == "exception":
        data.update({"waive": "record:red_team", "risk": "", "missing_evidence": "", "compensating_control": "",
                     "expires_at": (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0).isoformat()})
    print(records.render(data))
    return 0


def cmd_task(a: argparse.Namespace) -> int:
    try:
        t = tasks.parse_task(Path(a.file).read_text(encoding="utf-8"))
        if a.action == "check":
            print(json.dumps({"sha": t.sha, "commands": list(t.commands), "outputs": list(t.outputs),
                              "timeout_minutes": t.timeout_minutes}, indent=2))
            return 0
        root = Path(a.root)
        if a.action == "manifest":
            m = tasks.manifest(t, root)
            (root / "manifest.json").write_text(json.dumps(m, indent=2, sort_keys=True))
            print(json.dumps(m, indent=2, sort_keys=True))
            return 0
        expected = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        problems = tasks.verify(t, root, expected)
    except (tasks.TaskError, OSError, json.JSONDecodeError) as exc:
        print(f"FAILED: {exc}")
        return 1
    if problems:
        print("FAILED: " + "; ".join(problems))
        return 1
    print(f"verified {len(expected)} output(s)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="awf", description="Evidence-driven multi-agent workflow tools")
    ap.add_argument("--version", action="version", version=f"awf {__version__}")
    ap.add_argument("--policy", default="policy/policy.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("classify", help="classify the risk of a set of changed files")
    s.add_argument("files", nargs="*")
    s.add_argument("--proposed", choices=["R0", "R1", "R2", "R3"])
    s.add_argument("--validator", choices=["R0", "R1", "R2", "R3"])
    s.set_defaults(fn=cmd_classify)

    s = sub.add_parser("validate", help="validate record files (JSON or a comment with an awf-record block)")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("policy-check", help="validate a policy file")
    s.add_argument("path", nargs="?", default="policy/policy.yaml")
    s.set_defaults(fn=cmd_policy_check)

    s = sub.add_parser("policy-diff", help="exit 1 if NEW weakens OLD")
    s.add_argument("old")
    s.add_argument("new")
    s.set_defaults(fn=cmd_policy_diff)

    s = sub.add_parser("gate", help="evaluate a PR against the policy in force on its base")
    s.add_argument("--repo", required=True)
    s.add_argument("--pr", type=int)
    s.add_argument("--queue-ref", help="merge-queue head ref (gh-readonly-queue/...)")
    s.add_argument("--queue-sha", help="merge-queue candidate commit")
    s.add_argument("--apply", action="store_true", help="post status, comment, requests and label")
    s.add_argument("--exit-code", action="store_true", help="exit 1 unless ELIGIBLE")
    s.add_argument("--pusher", help="login that pushed the current head (claim guard)")
    s.set_defaults(fn=cmd_gate)

    s = sub.add_parser("claims", help="exit 1 if another holder has the claim")
    s.add_argument("--repo", required=True)
    s.add_argument("--pr", type=int, required=True)
    s.add_argument("--as", dest="as_login", required=True)
    s.set_defaults(fn=cmd_claims)

    s = sub.add_parser("release-check", help="verify a release authorization record")
    s.add_argument("--repo", required=True)
    s.add_argument("--issue", type=int, required=True)
    s.add_argument("--commit", required=True)
    s.add_argument("--version", dest="version", required=True)
    s.set_defaults(fn=cmd_release_check)

    s = sub.add_parser("release-stage", help="print the configured command for a release stage")
    s.add_argument("stage", choices=list(release.STAGES))
    s.set_defaults(fn=cmd_release_stage)

    s = sub.add_parser("metrics", help="engineering-system metrics for recent PRs")
    s.add_argument("--repo", required=True)
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--markdown", action="store_true")
    s.set_defaults(fn=cmd_metrics)

    s = sub.add_parser("task", help="check a task file, hash its outputs, or verify them before publication")
    s.add_argument("action", choices=["check", "manifest", "verify"])
    s.add_argument("file")
    s.add_argument("--root", default="task-output")
    s.set_defaults(fn=cmd_task)

    s = sub.add_parser("record", help="print a record skeleton")
    s.add_argument("type", choices=list(records_types()))
    s.add_argument("--head", required=True)
    s.add_argument("--base")
    s.add_argument("--verdict", default="pass", choices=["pass", "changes_required", "incomplete"])
    s.add_argument("--scope", nargs="*")
    s.set_defaults(fn=cmd_record)
    return ap


def records_types() -> tuple[str, ...]:
    from .policy import RECORD_TYPES
    return RECORD_TYPES


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "gate" and not (args.pr or args.queue_ref):
        print("gate needs --pr or --queue-ref")
        return 2
    try:
        return int(args.fn(args))
    except (PolicyError, GitHubError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
