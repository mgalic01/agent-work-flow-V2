# Risk classification

Validation is proportional to impact, not to the number of agents available.

## Tiers and minimum evidence

| Tier | Typical scope | Checks at head | Records at head |
| --- | --- | --- | --- |
| **R0 Trivial** | Non-semantic copy or formatting; no sensitive configuration | `awf-fast` | none (scope guard via protected paths) |
| **R1 Low** | Isolated refactor or routine fix, bounded impact | `awf-fast` | independent `review` (technical) |
| **R2 Significant** | Feature, behavior change, integration, material architecture | `awf-fast`, `awf-full` | `design_critique` + `review` (technical + specification) |
| **R3 Critical** | Security, access, money, destructive migration, safety, production control | `awf-fast`, `awf-full`, `awf-deep` | R2 + `red_team` + `owner_authorization`; reviews must name the current base |

The gate enforces [`policy/policy.yaml`](../policy/policy.yaml); a test fails if this
table and the policy disagree.

## How the tier is decided

1. The writer proposes a tier with a `risk:Rn` label or a `Risk: Rn` line in the PR body.
2. No proposal means the default tier (**R2**): ambiguous changes default upward.
3. Touching a protected path raises the tier to that path's minimum (tests, workflows,
   policy, schemas, lock files, the gate itself, the constitution).
4. An independent validator may raise the tier, never lower it.
5. A policy change that weakens any requirement is at least R2 and also needs the owner's
   authorization record, judged under the policy on the **target base**, not the PR's.

Small diffs to tests, workflow policy, permissions, infrastructure, data integrity or
acceptance criteria are never trivial.

## Exceptions

A reviewer outage does not imply approval. Route to an eligible independent alternative
([failover](ROLES.md#capability-based-failover)); if none can supply the evidence, the
change stays open.

The owner may waive one named requirement for one head with an `exception` record. It must
state the risk, missing evidence, compensating control and expiry (at most
`max_exception_days`). These can never be waived: independence, exact head, the
constitution, and the owner's own authorization record.

## Three acceptance questions

- **Technical:** does it work under the tested conditions?
- **Specification:** does it meet the independently reviewed requirements?
- **Product:** does it deliver the intended outcome, or show the hypothesis should be
  rejected?

The gate answers only the first two. The third is the owner's, after release and
observation.
