# Measure and improve

`awf metrics --repo <owner/repo> --days 30 --markdown` and the weekly **metrics**
workflow report:

| Measure | Meaning |
| --- | --- |
| median lead time | PR opened -> merged |
| median review wait | ready -> first review record |
| median rounds per PR | distinct heads that received review records |
| CI minutes | when supplied (not collected by default) |
| findings by disposition | fixed, refuted, accepted_risk, unresolved |
| exceptions | owner waivers used |
| owner interventions | records posted by owners |
| change failure rate | merged PRs later reverted / merged PRs |
| by tier | how much work lands in each tier |

Link these to product outcomes. Do **not** reward agents for raw finding counts or
approval volume; that distorts incentives.

## Improving the policy

Change `policy/policy.yaml` through a normal PR. The gate judges it under the policy on
the base branch; any weakening needs the owner's authorization record. Base each change on
measured evidence, and record the reason in `state/CURRENT.md`.

## Limits

This framework is a qualitative design. No improvement in cost, throughput, defect rate or
reliability has been measured yet. Establish a baseline with the metrics above, change one
thing at a time, and do not let process work displace the product.
