# Release lifecycle

A merge is not a release authorization. Release is its own lifecycle with its own
authority. For experimental projects, merging a result does not authorize live operation;
the project's acceptance and authorization rules still apply.

| Stage | Control | Where |
| --- | --- | --- |
| Build | Versioned immutable artifact with build provenance | `release.yml` job `build` + `actions/attest-build-provenance` |
| Staging | Validate in a representative non-production environment | job `staging`, GitHub environment `staging` |
| Authorization | Release risk, migration, access and rollback plan reviewed separately | `release_authorization` record on the release issue, checked by `awf release-check` |
| Deployment | Controlled rollout (flags, canary) where applicable | job `production`, environment `production` with required reviewers |
| Observation | Health, errors, security and product indicators for the window | job `observe` runs the health check |
| Rollback | Predefined thresholds, containment and rollback | `rollback.yml`, redeploys a previous tag |

## How to release

1. Open a release issue with the **Release request** form (version, commit, risk summary,
   rollback plan, observation window).
2. The owner (or a `releaser`) posts a `release_authorization` record naming that exact
   commit and version.
3. Run **Actions -> release** with the tag and the issue number. Each stage runs only if
   its command is configured in `policy.release`; an unconfigured stage **fails closed**
   and says so.
4. The `production` environment pauses for its required reviewer before deploying.
5. If observation fails, run **Actions -> rollback** with the last good tag.

Configure the commands in `policy/policy.yaml` (`build_command`, `deploy_staging_command`,
`deploy_production_command`, `health_check_command`, `rollback_command`) and the
environments in repository settings ([SETUP](SETUP.md)).
