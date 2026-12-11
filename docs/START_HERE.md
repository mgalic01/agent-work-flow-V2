# Start here

Every agent, every session, in this order. Keep it short; details live in the linked
pages.

1. **Read the rules in force:** [CONSTITUTION](CONSTITUTION.md) (never waived) and
   [`policy/policy.yaml`](../policy/policy.yaml) (tiers, roles, actors). Historical notes
   in [`archive/`](../archive/) inform but never override them.
2. **Read the current state:** [`state/CURRENT.md`](../state/CURRENT.md), then the open PRs
   and their `awf status` comments. Facts come from the repository (head SHA, checks,
   records, claims), not from memory or old notes.
3. **Check the claim** before editing or merging: `awf claims --repo <r> --pr <n> --as <you>`.
   Exit 1 means someone else holds it: comment instead of pushing.
4. **Do your role only** ([ROLES](ROLES.md)). Writers write; reviewers report; nobody
   approves their own work.
5. **Name the exact head** in every record. Post evidence as an `awf-record` block
   ([RECORDS](RECORDS.md)). `awf record <type> --head <sha>` prints a skeleton.
6. **Never treat silence, a timeout or a failed tool as approval.** Ask the orchestrator's
   failover route or escalate to the owner.
7. **Before ending:** release your claim, leave a handoff (what changed, evidence, what is
   unverified, next action), and update `state/CURRENT.md` if the project state moved.
