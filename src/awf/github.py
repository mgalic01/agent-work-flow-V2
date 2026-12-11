"""Minimal GitHub REST client and snapshot builder (standard library only).

Every read that fails is recorded in `fetch_errors`, which the gate treats as a
blocking requirement: unknown state never becomes approval.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import Any

from .claims import Comment
from .gate import Snapshot
from .policy import Policy, load_policy_text, weakening_changes
from .records import ParseIssue, Record, parse_comment

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")


class GitHubError(RuntimeError):
    pass


class Client:
    def __init__(self, repo: str, token: str | None = None, api: str = API) -> None:
        self.repo = repo
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        self.api = api.rstrip("/")

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None,
             accept: str = "application/vnd.github+json") -> Any:
        url = path if path.startswith("https://") else f"{self.api}{path}"
        if not url.startswith(("https://", "http://localhost")):
            raise GitHubError(f"refusing non-https URL {url}")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 (scheme checked above)
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https API)
                raw = resp.read()
                return json.loads(raw) if raw and accept.endswith("json") else raw.decode()
        except urllib.error.HTTPError as exc:
            raise GitHubError(f"{method} {path}: HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise GitHubError(f"{method} {path}: {exc.reason}") from exc

    def get(self, path: str, **kw: Any) -> Any:
        return self._req("GET", path, **kw)

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self._req("POST", path, body)

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._req("PATCH", path, body)

    def delete(self, path: str) -> Any:
        return self._req("DELETE", path)

    def paged(self, path: str, key: str | None = None, limit: int = 3000) -> list[Any]:
        out: list[Any] = []
        sep = "&" if "?" in path else "?"
        page = 1
        while len(out) < limit:
            chunk = self.get(f"{path}{sep}per_page=100&page={page}")
            items = chunk.get(key, []) if key else chunk
            if not items:
                break
            out.extend(items)
            if len(items) < 100:
                break
            page += 1
        return out

    def file_at(self, path: str, ref: str) -> str:
        return self.get(f"/repos/{self.repo}/contents/{path}?ref={ref}", accept="application/vnd.github.raw")


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def check_conclusions(client: Client, sha: str) -> dict[str, str]:
    """Latest conclusion per check name on a commit ('pending' while running)."""
    runs = client.paged(f"/repos/{client.repo}/commits/{sha}/check-runs", key="check_runs")
    latest: dict[str, tuple[str, str]] = {}
    for run in runs:
        name = run["name"]
        started = run.get("started_at") or ""
        concl = run.get("conclusion") or ("pending" if run.get("status") != "completed" else "unknown")
        if name not in latest or started > latest[name][0]:
            latest[name] = (started, concl)
    return {k: v[1] for k, v in latest.items()}


def comments_for(client: Client, pr: int) -> list[dict[str, Any]]:
    return client.paged(f"/repos/{client.repo}/issues/{pr}/comments")


def build_snapshot(client: Client, policy: Policy, pr_number: int, now: datetime | None = None,
                   integrated_sha: str | None = None) -> tuple[Snapshot, list[ParseIssue], list[Comment]]:
    now = now or datetime.now(UTC)
    errors: list[str] = []

    def attempt(label: str, fn: Any, default: Any) -> Any:
        try:
            return fn()
        except GitHubError as exc:
            errors.append(f"{label}: {exc}")
            return default

    pr = attempt("pull request", lambda: client.get(f"/repos/{client.repo}/pulls/{pr_number}"), None)
    if pr is None:
        raise GitHubError(f"cannot read PR #{pr_number}: {errors}")
    head, base_ref = pr["head"]["sha"], pr["base"]["ref"]
    base_tip = attempt("base branch", lambda: client.get(f"/repos/{client.repo}/branches/{base_ref}")["commit"]["sha"],
                       pr["base"]["sha"])
    compare = attempt("compare", lambda: client.get(f"/repos/{client.repo}/compare/{base_tip}...{head}"), {})
    up_to_date = compare.get("behind_by", 1) == 0 if compare else False
    files = attempt("files", lambda: [f["filename"] for f in client.paged(f"/repos/{client.repo}/pulls/{pr_number}/files")], [])
    commits = attempt("commits", lambda: client.paged(f"/repos/{client.repo}/pulls/{pr_number}/commits"), [])
    commit_authors = frozenset(
        login for c in commits for login in ((c.get("author") or {}).get("login"), (c.get("committer") or {}).get("login"))
        if login and login != "web-flow"
    )
    raw_comments = attempt("comments", lambda: comments_for(client, pr_number), [])
    records: list[Record] = []
    issues: list[ParseIssue] = []
    claim_comments: list[Comment] = []
    for c in raw_comments:
        login = (c.get("user") or {}).get("login", "")
        created = ts(c["created_at"])
        parsed = parse_comment(c.get("body") or "", login, created, source=c.get("html_url", ""))
        records += parsed.records
        issues += parsed.issues
        claim_comments.append(Comment(login, created, c.get("body") or ""))
    checks = attempt("checks", lambda: check_conclusions(client, head), {})
    integrated = attempt("integrated checks", lambda: check_conclusions(client, integrated_sha), {}) if integrated_sha else None

    weakening: list[str] = []
    if any(f.startswith("policy/") for f in files):
        def diff() -> list[str]:
            old = load_policy_text(client.file_at("policy/policy.yaml", base_tip))
            try:
                new = load_policy_text(client.file_at("policy/policy.yaml", head))
            except Exception as exc:  # a broken new policy is itself a weakening
                return [f"new policy does not load: {exc}"]
            return weakening_changes(old, new)
        weakening = attempt("policy diff", diff, ["policy diff could not be computed"])

    snap = Snapshot(
        pr_number=pr_number,
        author=pr["user"]["login"],
        commit_authors=commit_authors,
        head_sha=head,
        base_sha=base_tip,
        up_to_date=up_to_date,
        changed_files=tuple(files),
        labels=tuple(lab["name"] for lab in pr.get("labels", [])),
        body=pr.get("body") or "",
        records=tuple(records),
        checks=checks,
        now=now,
        policy_weakening=tuple(weakening),
        draft=bool(pr.get("draft")),
        in_merge_queue=integrated_sha is not None,
        integrated_checks=integrated,
        fetch_errors=tuple(errors),
    )
    return snap, issues, claim_comments
