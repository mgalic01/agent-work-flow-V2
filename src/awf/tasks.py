"""Scoped task files for the task runner, and validation of what a run produced.

A task file is Markdown with one fenced block:

    ```awf-task
    {"sha": "<full commit>", "commands": ["..."], "outputs": ["out/report.json"],
     "timeout_minutes": 60, "goal": "...", "stop_conditions": "..."}
    ```

The runner executes exactly those commands at exactly that commit. The publisher (a
separate, clean job) accepts only the declared outputs, checks their hashes, and turns
anything else into a failed task.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_TASK = re.compile(r"```awf-task[ \t]*\r?\n(.*?)\r?\n```", re.DOTALL)
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")  # SHA-1 or SHA-256 repositories
MAX_TIMEOUT = 240
MAX_OUTPUT_BYTES = 200 * 1024 * 1024


class TaskError(ValueError):
    pass


@dataclass(frozen=True)
class Task:
    sha: str
    commands: tuple[str, ...]
    outputs: tuple[str, ...]
    timeout_minutes: int
    goal: str
    stop_conditions: str


def _safe_rel(path: str) -> bool:
    p = PurePosixPath(path)
    return bool(path) and not p.is_absolute() and ".." not in p.parts and not path.startswith(("~", ".git/"))


def parse_task(text: str) -> Task:
    blocks = _TASK.findall(text)
    if len(blocks) != 1:
        raise TaskError(f"expected exactly one awf-task block, found {len(blocks)}")
    try:
        d = json.loads(blocks[0])
    except json.JSONDecodeError as exc:
        raise TaskError(f"awf-task block is not JSON: {exc.msg}") from exc
    if not isinstance(d, dict):
        raise TaskError("awf-task block must be an object")
    unknown = set(d) - {"sha", "commands", "outputs", "timeout_minutes", "goal", "stop_conditions"}
    if unknown:
        raise TaskError(f"unknown fields: {sorted(unknown)}")
    sha = str(d.get("sha", ""))
    if not _SHA.match(sha):
        raise TaskError("sha must be a full commit ID (40 or 64 hex characters)")
    commands = d.get("commands")
    if not isinstance(commands, list) or not commands or not all(isinstance(c, str) and c.strip() for c in commands):
        raise TaskError("commands must be a non-empty list of strings")
    outputs = d.get("outputs") or []
    if not isinstance(outputs, list) or not all(isinstance(o, str) and _safe_rel(o) for o in outputs):
        raise TaskError("outputs must be relative paths inside the workspace")
    timeout = d.get("timeout_minutes", 60)
    if not isinstance(timeout, int) or not 1 <= timeout <= MAX_TIMEOUT:
        raise TaskError(f"timeout_minutes must be 1..{MAX_TIMEOUT}")
    for field in ("goal", "stop_conditions"):
        if not str(d.get(field, "")).strip():
            raise TaskError(f"{field} is required")
    return Task(sha, tuple(commands), tuple(outputs), timeout, str(d["goal"]), str(d["stop_conditions"]))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(task: Task, root: Path) -> dict[str, str]:
    """Hash every declared output. Missing outputs raise: an incomplete run is a failed task."""
    out: dict[str, str] = {}
    for rel in task.outputs:
        raw = root / rel
        links = [q for q in [raw, *raw.parents] if q.is_relative_to(root) and q != root and q.is_symlink()]
        p = raw.resolve()
        if links or not p.is_relative_to(root.resolve()) or not p.is_file():
            raise TaskError(f"declared output missing or not a regular file: {rel}")
        if p.stat().st_size > MAX_OUTPUT_BYTES:
            raise TaskError(f"output too large: {rel}")
        out[rel] = sha256(p)
    return out


def verify(task: Task, root: Path, expected: dict[str, str]) -> list[str]:
    """Publisher-side check in a clean job: exactly the declared files, same hashes."""
    problems = []
    if set(expected) != set(task.outputs):
        problems.append(f"manifest names {sorted(expected)}, task declares {sorted(task.outputs)}")
    present = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and p.name != "manifest.json"}
    extra = sorted(present - set(task.outputs))
    if extra:
        problems.append(f"undeclared files: {extra}")
    for rel, digest in expected.items():
        p = root / rel
        if not p.is_file():
            problems.append(f"missing {rel}")
        elif sha256(p) != digest:
            problems.append(f"hash mismatch for {rel}")
    return problems
