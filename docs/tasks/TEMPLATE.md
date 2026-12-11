# Task: <short title>

Copy to `docs/tasks/YYYY-MM-DD-<topic>.md`, fill in, and merge it through a normal PR
(the task file is reviewed like code). Then the owner runs **Actions -> task-runner** with
this path and the same full SHA.

- **Why:** what this run must show, and which decision it feeds.
- **Validity checks:** what makes the result valid or invalid.
- **Report:** what to post, where, and in which record (`task_report`).
- **Not allowed:** changing source, tests, config or data; fetching anything not listed;
  rerunning to get a better result; omitting failed runs.

```awf-task
{
  "sha": "<full 40-character commit the task runs at>",
  "goal": "One sentence: what this run establishes",
  "commands": [
    "mkdir -p out",
    "pytest -q --junitxml=out/junit.xml"
  ],
  "outputs": ["out/junit.xml"],
  "timeout_minutes": 60,
  "stop_conditions": "Stop on the first failing command, keep everything, report. Never retry silently."
}
```
