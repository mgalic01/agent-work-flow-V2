# Testing and verification

Automate repeatable checks; make critical assertions hard to falsify.

| Verification type | What it shows | Here |
| --- | --- | --- |
| Static and dependency | Formatting, types, dependency exposure, basic security rules | `ruff` (incl. bandit rules), `pip-audit` |
| Unit and regression | Local behavior; old defects do not return | `tests/test_*.py` |
| Integration and contracts | Components and APIs interact as intended | `tests/test_cli_github.py` (fake REST API), record schema |
| Property-based | Invariants hold across generated inputs | `tests/test_deep.py` (Hypothesis) |
| Mutation | Deliberate faults are caught by the tests | `mutmut` on the gate, risk, claims, records, policy |
| Fuzz and adversarial | Malformed input cannot break assumptions | fuzzed comments and records in `test_deep.py` |
| Fault injection and performance | Outages fail closed; load is handled | each API endpoint failing; 5,000 records; 20,000 claims |
| System and acceptance | End-to-end and product criteria | per project; owner judges product acceptance |

## Three execution depths

| Lane | Check name | When | Target |
| --- | --- | --- | --- |
| **Fast** | `awf-fast` | every push to a PR | 1-3 minutes: lint, schema/policy validation, tests with few property examples |
| **Full** | `awf-full` | every push (required from R2) and the merge queue | complete suite with coverage >= 85%, dependency audit |
| **Deep** | `awf-deep` | R3 PRs on demand (`deep` label), merge queue, and weekly | 1,500 examples per property, mutation testing, fault injection, performance |

A fast pass never substitutes for a required full check.

## Reproducibility

Pin the code (head SHA), dependencies, configuration, input data and seeds. Records carry
the actual `commands` run and their limits. Tests written by the author can repeat the
author's misconception; independent properties, counterexamples and mutation testing
are there to catch that. Test success is not product acceptance.

## Run locally

```bash
pip install -e ".[dev]"
ruff check src tests
pytest -q                                 # fast lane
pytest -q --cov                           # full lane
HYPOTHESIS_PROFILE=deep pytest -q         # deep properties
mutmut run                                # mutation testing
```
