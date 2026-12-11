"""Keep docs, workflows and policy consistent with each other."""

from __future__ import annotations

import re

import pytest
import yaml

from awf.policy import load_policy
from tests.conftest import ROOT

WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
POLICY = load_policy(ROOT / "policy" / "policy.yaml")


def wf(path):
    data = yaml.safe_load(path.read_text())
    data["on"] = data.pop(True, data.get("on"))  # YAML 1.1 reads `on:` as True
    return data


def test_risk_doc_matches_policy():
    text = (ROOT / "docs" / "RISK.md").read_text()
    for tier, rule in POLICY.tiers.items():
        row = next(line for line in text.splitlines() if line.startswith(f"| **{tier} "))
        cells = row.split("|")
        assert set(re.findall(r"awf-\w+", cells[3])) == set(rule.checks), tier
        for rtype in rule.records:
            assert rtype in row or (tier == "R3" and "R2 +" in row), (tier, rtype)


def test_every_required_check_has_a_job_with_that_name():
    names = {job.get("name") for p in WORKFLOWS for job in wf(p)["jobs"].values()}
    for rule in POLICY.tiers.values():
        for check in rule.checks:
            assert check in names, check


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_actions_pinned_by_full_sha(path):
    for line in path.read_text().splitlines():
        m = re.match(r"\s*(?:-\s*)?uses:\s*([^\s#]+)", line)
        if m and not m.group(1).startswith("./"):
            assert re.search(r"@[0-9a-f]{40}$", m.group(1)), line


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_default_permissions_are_read_only(path):
    perms = wf(path)["permissions"]
    if path.name == "orchestrator.yml":
        assert perms["contents"] == "read"
        assert set(perms) == {"contents", "checks", "statuses", "pull-requests", "issues"}
    else:
        assert perms == {"contents": "read"} or set(perms.values()) == {"read"}


def test_privileged_workflows_never_check_out_pr_code():
    for name in ("orchestrator.yml",):
        text = (ROOT / ".github" / "workflows" / name).read_text()
        assert "pull_request_target" in text
        assert "github.event.pull_request.head" not in text
        assert "ref: ${{ github.event.repository.default_branch }}" in text


def test_pr_code_workflows_have_no_secrets():
    for p in WORKFLOWS:
        if "pull_request:" in p.read_text():
            assert "${{ secrets." not in p.read_text(), p.name


def test_markdown_links_resolve():
    for md in [ROOT / "README.md", ROOT / "AGENTS.md", *(ROOT / "docs").glob("*.md")]:
        for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", md.read_text()):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            assert (md.parent / target).exists(), f"{md.name} -> {target}"


def test_task_template_is_a_valid_task_once_filled():
    from awf import tasks
    text = (ROOT / "docs" / "tasks" / "TEMPLATE.md").read_text().replace(
        "<full commit ID the task runs at (40 or 64 hex)>", "a" * 40)
    assert tasks.parse_task(text).outputs == ("out/junit.xml",)


def test_constitution_is_protected_at_r3():
    assert dict(POLICY.protected_paths)["docs/CONSTITUTION.md"] == "R3"
