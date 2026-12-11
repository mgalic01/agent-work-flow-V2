"""Compute the mutation score from `mutmut results --all true` and fail under a minimum.

Score = (killed + timeout) / (all mutants except skipped). Survivors are listed so that a
reviewer can tell an equivalent mutant from a missing test.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections import Counter


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minimum", type=float, default=75.0)
    args = ap.parse_args()
    out = subprocess.run(["mutmut", "results", "--all", "true"], capture_output=True, text=True, check=False).stdout  # noqa: S607 (mutmut from the venv PATH)
    statuses = Counter()
    survivors = []
    for line in out.splitlines():
        if ":" not in line:
            continue
        name, status = (part.strip() for part in line.rsplit(":", 1))
        statuses[status] += 1
        if status == "survived":
            survivors.append(name)
    counted = sum(n for s, n in statuses.items() if s != "skipped")
    if counted == 0:
        print("no mutation results: failing closed")
        return 1
    caught = statuses["killed"] + statuses["timeout"]
    score = 100.0 * caught / counted
    print(f"mutation score {score:.1f}% ({caught}/{counted}); statuses: {dict(statuses)}")
    for name in survivors[:200]:
        print(f"  survived: {name}")
    if score < args.minimum:
        print(f"below the minimum of {args.minimum}%")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
