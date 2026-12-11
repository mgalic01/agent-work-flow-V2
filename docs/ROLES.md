# Roles and separation of duties

Roles define permissions and responsibilities; vendors are interchangeable. Map any
person, bot or app login to roles in `policy/policy.yaml` under `actors.members`.

| Role | Primary responsibility | Limit of authority |
| --- | --- | --- |
| Product owner | Goals, priorities, material trade-offs, risk tolerance, exceptions | Cannot turn missing evidence into proof; explicit, expiring exceptions only |
| Architect | Alternatives, design, interfaces, verification plan | Does not approve material designs alone |
| Design critic | Challenges premise, simplicity, failure modes, acceptance criteria | No implementation or approval of own design |
| Implementation agent | Owns the branch, writes code and tests, fixes findings, batches changes | No self-approval; respects claims |
| Independent reviewer | Checks the exact revision: spec, code, tests, failure paths | Read-only on the reviewed branch; declares limitations |
| Red team / verifier | Tries to falsify critical properties and reproduce defects | Isolated tests only; no production probing |
| Scoped task runner | Runs reviewed tasks on pinned code and data; emits validated evidence | No source changes, credentials or scope expansion |
| CI / policy controller | Runs reproducible checks and computes gate state | Mechanical eligibility is not product judgment |
| Authorized merger / releaser | Deliberate merge decision; separate release decision | Only within explicit policy and permissions |

## Which role produces which record

| Record | Roles allowed (policy `record_roles`) |
| --- | --- |
| `design_critique` | design_critic |
| `review` | independent_reviewer |
| `red_team` | red_team |
| `owner_authorization`, `exception` | product_owner |
| `release_authorization` | product_owner, releaser |
| `task_report` | task_runner |

## Independence

A record from the PR author, a commit author, or any login sharing their `principal` is
ignored. Give every interface of the same agent the same principal, so (for example) a
cloud and a desktop instance of one product cannot review each other.

## Capability-based failover

The orchestrator names the capability first (the record type), then routes to eligible
actors: allowed by role, independent of the authors, and not already declined, timed out,
rate-limited or failed at this head. One request per principal per head. If nobody is
eligible, it escalates to the owner and the PR stays open. It never lowers the tier to keep
work moving.

## Review behavior

- For R2/R3, write your first pass **independently** (`"independent_first_pass": true`)
  before reading other reviewers' verdicts. Then compare and discuss.
- Findings are settled by reproducible evidence, not by majority vote.
- Every finding gets an owner and a disposition: `fixed`, `refuted` (with evidence),
  `accepted_risk` (owner only, via exception) or `unresolved`.
- Report findings; do not edit another writer's branch.
