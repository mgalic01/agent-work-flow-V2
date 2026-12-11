# Evidence records

Every piece of evidence or authority is a JSON record in a fenced block in a PR (or
release issue) comment:

````markdown
Reviewed the change; one blocking issue in the retry path.

```awf-record
{
  "awf_record": 1,
  "type": "review",
  "head_sha": "<full current commit ID>",
  "base_sha": "<full target base commit ID>",
  "status": "completed",
  "verdict": "changes_required",
  "risk_class": "R2",
  "scope": ["technical", "specification"],
  "findings": [
    {"id": "F-001", "severity": "blocking", "title": "Retry loop never stops on 4xx",
     "disposition": "open", "file": "src/client.py"}
  ],
  "blocking_findings": ["F-001"],
  "evidence": ["<validated test artifact ID>"],
  "commands": ["pytest -q tests/test_client.py"],
  "limitations": ["No production access"],
  "next_action": "writer_fix",
  "independent_first_pass": true
}
```
````

The schema is [`src/awf/schemas/record.schema.json`](../src/awf/schemas/record.schema.json).
Validate locally with `awf validate <file>`; print a skeleton with
`awf record review --head <sha> --base <sha>`.

## Rules the gate applies

- **Authority comes from the authenticated poster.** `reviewer_role` is informational.
  A record from a login with no matching role in policy is ignored.
- **Exact head.** Only records naming the current head count. For R3, reviews must also
  name the current base.
- **Latest per principal.** A reviewer's newest record at the head replaces its earlier
  ones at the same head.
- **Only `status: completed` + `verdict: pass` + no open blocking finding is approval.**
  `timed_out`, `rate_limited`, `declined`, `failed` and `incomplete` are not.
- **One blocking finding anywhere at the head blocks the merge**, even if another reviewer
  passed.
- **Invalid records are listed in the status comment and ignored**, never guessed at.

## Record types

| Type | Required fields beyond the basics |
| --- | --- |
| `design_critique`, `review`, `red_team` | `verdict`; `scope` for review and red team |
| `owner_authorization` | `verdict: pass` from an owner |
| `exception` | `waive` (`check:<name>` or `record:<type>`), `risk`, `missing_evidence`, `compensating_control`, `expires_at` (with timezone) |
| `release_authorization` | `version`, `commit_sha`, `risk_summary`, `rollback_plan`, `observation_window_minutes` |
| `task_report` | `verdict`; `task_file`, `commands`, `artifacts` (name + sha256) |

## Handoff (prose beside every record)

Head and base, scope and role, verdict, findings, what was actually executed, what remains
unverified, and the next action. No silent approval, no stale verdict.
