# Change lifecycle

Review before expensive implementation. Twelve steps; the gate enforces 06-11.

| # | Step | What happens | Evidence / control |
| --- | --- | --- | --- |
| 01 | Intake | Goal, acceptance criteria, exclusions, affected systems, dependencies, failure modes; writer proposes a tier | Work-item issue form (`REQUESTED`) |
| 02 | Design | Alternatives, plan, interfaces, failure modes, evidence plan | Design doc or issue comment |
| 03 | Critique | Independent challenge of necessity, simplicity, testability; resolve scope | `design_critique` record (R2/R3) -> `DESIGN_READY` |
| 04 | Build | One named writer, isolated branch, claim taken | `/claim`, draft PR (`IMPLEMENTING`) |
| 05 | Preflight | Fast targeted checks before a review-ready push; batch related fixes | Local `pytest`, `ruff` |
| 06 | Freeze | Full PR head SHA and target base SHA recorded | PR marked ready (`REVIEW_READY`) |
| 07 | Verify | Fast / full / deep CI on the exact head; actual commands recorded | `awf-fast`, `awf-full`, `awf-deep` checks |
| 08 | Peer review | Independent first pass, exact-head verdict | `review` record |
| 09 | Red team | Critical cases: try to disprove, reproduce failures | `red_team` record (R3) |
| 10 | Adjudicate | Every finding gets a disposition; policy and claims verified | `awf-gate` status: `FIX_REQUIRED` or `ELIGIBLE` |
| 11 | Merge queue | Integrated candidate re-tested against the actual base; authorized decision | merge queue or strict up-to-date (`QUEUED` -> `MERGED`) |
| 12 | Release | Build, stage, authorize, deploy, observe, roll back | [RELEASE](RELEASE.md) |

Steps 07-09 run in parallel against the frozen candidate.

## States

```
REQUESTED -> DESIGN_READY -> IMPLEMENTING -> REVIEW_READY -> VERIFYING
          -> FIX_REQUIRED | ELIGIBLE -> QUEUED -> MERGED
```

The orchestrator derives the state from evidence on every event and writes it as the
single `awf-state:<STATE>` label and the `awf status` comment. Allowed transitions are in
[`src/awf/state.py`](../src/awf/state.py); anything else is rejected.

## The fix loop

A blocking finding or failed check gives `FIX_REQUIRED`. The writer fixes at a **new
head**; every check and record must then cover that head. Old verdicts stay as history and
never carry forward.

## Merge concurrency

Two PRs reviewed separately can conflict when combined. With `merge.mode: queue`, GitHub's
merge queue re-runs the checks on the integrated candidate and the gate verifies them. With
`merge.mode: strict` (the default, works on every plan), the branch must contain the
current base tip. If the head changes, all evidence must be re-established; if only the
base changes, integrated checks re-run, and R3 reviews must name the new base.
