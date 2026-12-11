# Setup

What the repository settings must say for the controls to be real. The code cannot set
these for you; until they are set, the gate only advises.

## 1. Map your agents to roles

Edit `policy/policy.yaml` -> `actors.members` (through a PR; it is R2 and, because it adds
authority, needs the owner's authorization record):

```yaml
actors:
  owners: [mgalic01]
  members:
    reviewer-bot-a[bot]: {principal: vendor-a, roles: [independent_reviewer, design_critic]}
    vendor-a-desktop:    {principal: vendor-a, roles: [independent_reviewer]}   # same principal: not independent of the bot
    reviewer-bot-b[bot]: {principal: vendor-b, roles: [independent_reviewer, red_team]}
    task-runner[bot]:    {principal: runner,   roles: [task_runner]}
```

Use the exact login GitHub shows as the comment author. Anything not listed has no
authority.

## 2. Protect `main` (Settings -> Rules -> Rulesets)

- Require a pull request before merging; dismiss stale approvals on new pushes.
- Required status checks: **`awf-gate`**, **`awf-fast`** (add `awf-full` if most work is
  R2+). The gate itself requires the rest per tier.
- Require branches to be up to date (matches `merge.mode: strict`), **or** enable the merge
  queue and set `merge.mode: queue`.
- Require review from Code Owners (protects policy, workflows, gate and constitution).
- Block force pushes and deletions. Do not allow bypass, including for administrators,
  except a documented emergency.

## 3. Actions settings

- Workflow permissions: **read repository contents** by default (each workflow asks for what
  it needs).
- Require approval for workflows from outside collaborators.
- Allow only actions pinned to a full SHA, from GitHub and verified creators.

## 4. Environments (Settings -> Environments)

- `staging`: deployment secrets for staging only.
- `production`: **required reviewers = the owner (or releasers)**, deployment branch/tag
  rule `v*`, production secrets here and nowhere else.

## 5. Labels

Create `risk:R0`, `risk:R1`, `risk:R2`, `risk:R3`, `deep`, `release`, and the
`awf-state:*` labels (the orchestrator creates the state labels if missing).

## 6. Release commands

Fill `policy.release.*_command` for your product. Until then every release stage fails
closed with "not configured".

## 7. Local tools

```bash
pip install -e ".[dev]"
awf policy-check
awf record review --head $(git rev-parse HEAD) --base $(git rev-parse origin/main)
awf claims --repo mgalic01/agent-work-flow-V2 --pr 12 --as <you>
```
