# Rollout

All five phases of the V2 proposal are built here. "Built" means the code, workflows and
docs exist and are tested; it does not mean they have been measured in use. Pilot them in
order, set a baseline with `awf metrics`, and revise the policy on evidence.

| Phase | Implements | Where | Success signal |
| --- | --- | --- | --- |
| 1 | Risk tiers, short current-state docs, early design critique | `policy/policy.yaml`, `src/awf/risk.py`, [START_HERE](START_HERE.md), `state/CURRENT.md`, `design_critique` records | Less unnecessary work; no weakened critical controls |
| 2 | Structured verdicts, independent first pass, explicit reviewer failover | `src/awf/records.py` + schema, `src/awf/failover.py`, `independent_first_pass` | Fewer stale requests and duplicated reviews |
| 3 | Fast / full / deep CI, targeted adversarial verification | `fast-ci.yml`, `full-ci.yml`, `deep-validation.yml`, `red_team` records, mutation testing | Faster feedback; stronger evidence for critical changes |
| 4 | Deterministic orchestration, integrated merge queue | `src/awf/gate.py`, `state.py`, `orchestrator.py`, `claims.py`, `queue.py`, `orchestrator.yml` | Fewer coordination races; trustworthy gate state |
| 5 | Release authorization, observability, continuous policy review | `release.yml`, `rollback.yml`, `src/awf/release.py`, `metrics.yml`, policy weakening detection | Better delivery reliability; measured product value |

## What carries over from the original workflow

Exact-head verification, independent review, scoped task execution, claims, reproducible
evidence and deliberate merge authority. V2 adds risk-proportionate requirements, early
design critique, structured records, adversarial testing and a post-merge lifecycle.

## Known limits

- Reviewer agents still need their own triggers (a mention, an app, a manual run). The
  orchestrator asks the right logins once per head; it does not start vendor tools.
- `workflow_run` does not carry fork PR numbers, so for fork PRs the gate refreshes on the
  next PR event or comment.
- The merge queue is only available on some plans; `merge.mode: strict` works everywhere.
- CI minutes are not collected by `awf metrics` yet.
