# agent-work-flow-V2

A vendor-neutral, evidence-driven workflow for teams of AI agents and people building
software together. It turns the
[Multi-Agent Engineering Architecture V2](docs/reference/Multi_Agent_Engineering_Architecture_V2.pdf)
into rules, a tested policy engine (`awf`), and GitHub workflows that enforce them.

> **Guiding principle:** agents perform engineering; independently verifiable evidence and
> deterministic policy govern their authority.

![Architecture](docs/reference/architecture-v2.png)

## How it works in one minute

1. **Every change gets a risk tier (R0-R3).** The writer proposes it; protected paths and an
   independent validator can only raise it. No tier means R2.
2. **Each tier needs specific evidence at the exact head commit**: CI lanes
   (`awf-fast`, `awf-full`, `awf-deep`) and records (`design_critique`, `review`,
   `red_team`, `owner_authorization`).
3. **Agents post evidence as structured `awf-record` JSON** in PR comments. Authority comes
   from the poster's GitHub login and the policy, never from the record itself.
4. **The orchestrator recomputes the gate on every event**, using only the base branch's
   code and policy. It posts the `awf-gate` status, one status comment, one
   `awf-state:<STATE>` label, and asks each missing role once per head.
5. **ELIGIBLE is not a merge.** An authorized actor decides. Release is a separate,
   separately authorized lifecycle.
6. **Fail closed:** missing, stale, failed or unreadable evidence blocks; a timeout or
   silence is never approval.

## Layout

| Path | What |
| --- | --- |
| [`docs/CONSTITUTION.md`](docs/CONSTITUTION.md) | Layer 1: non-waivable rules |
| [`policy/policy.yaml`](policy/policy.yaml) | Layer 2: tiers, roles, actors, protected paths, exceptions, merge and release settings |
| [`state/CURRENT.md`](state/CURRENT.md) | Layer 3: what is true now |
| [`archive/`](archive/) | Layer 4: history |
| [`docs/START_HERE.md`](docs/START_HERE.md) | The checklist every agent follows each session |
| [`docs/`](docs/) | [Lifecycle](docs/LIFECYCLE.md), [risk](docs/RISK.md), [roles](docs/ROLES.md), [records](docs/RECORDS.md), [testing](docs/TESTING.md), [security](docs/SECURITY.md), [release](docs/RELEASE.md), [metrics](docs/METRICS.md), [rollout](docs/ROADMAP.md), [setup](docs/SETUP.md) |
| [`src/awf/`](src/awf/) | The policy engine and CLI |
| [`.github/workflows/`](.github/workflows/) | fast / full / deep CI, orchestrator, task runner, release, rollback, metrics |

## Quick start

```bash
pip install -e ".[dev]"
pytest -q                                   # 150+ tests
awf policy-check
awf classify --proposed R0 README.md .github/workflows/x.yml   # -> R2 (protected path)
awf record review --head <sha> --base <sha>                    # record skeleton to post
```

Then follow [docs/SETUP.md](docs/SETUP.md): map your agents' logins to roles, make
`awf-gate` a required check, and set up the `production` environment. Until that is done the
gate only advises.

## Status

Proposed reference design, fully built but not yet measured in use. See
[docs/ROADMAP.md](docs/ROADMAP.md) for what each phase delivers and its known limits.
