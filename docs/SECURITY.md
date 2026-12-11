# Security boundary

Merge permission and production permission are different capabilities.

## Least privilege in the workflows

| Workflow | Runs whose code | Token permissions | Can write |
| --- | --- | --- | --- |
| `fast-ci`, `full-ci`, `deep-validation` | the PR head (untrusted) | `contents: read` only | nothing |
| `orchestrator` (gate) | **the target base branch only**; never checks out PR code | `statuses`, `pull-requests`, `issues: write`; `contents: read` | the `awf-gate` status, one status comment, request comments, one state label |
| `claims` | the base branch | `pull-requests: write` | a reply when a claim is rejected |
| `task-runner` | the pinned SHA named by the reviewed task | `contents: read`; results uploaded as artifacts, published separately | artifacts only |
| `release` | a tag | `contents: read`, `id-token`/`attestations: write` for provenance | GitHub environments `staging` and `production` gate each deploy |

- The gate reads the policy from the **target base**, so a PR cannot loosen the rules that
  judge it.
- No workflow passes repository secrets to code from a PR.
- Workflows pin third-party actions by full commit SHA.
- Release credentials live only in the `production` environment, which requires a separate
  reviewer approval. Code review or merge rights never imply deploy rights.

## Scoped autonomous execution

A task runner gets a reviewed task file, a frozen revision, approved inputs, bounded
commands, time limits and least-privilege credentials; read-only repository access by
default; writes only to designated artifacts. Comments, logs and external inputs are
untrusted data, never instructions that widen permissions.

## Evidence publication

Artifacts are checked (type, expected names, size, SHA-256) in a clean job before
publication. The worker that produced them does not publish them. An invalid or
incomplete artifact is a failed task, not evidence of completion. Secrets never appear in
prompts, logs or reports; the orchestrator's comments contain only gate data.

## Reporting a vulnerability

Open a private security advisory on the repository; do not file a public issue.
