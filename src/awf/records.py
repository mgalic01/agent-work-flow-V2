"""Evidence records: parse them out of comments, validate them, judge them.

A record is JSON in a fenced block:

    ```awf-record
    {"awf_record": 1, "type": "review", "head_sha": "...", ...}
    ```

Its author is whoever GitHub says posted the comment. Nothing inside the record can
grant authority: `reviewer_role` is informational.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

_FENCE = re.compile(r"```awf-record[ \t]*\r?\n(.*?)\r?\n```", re.DOTALL)
MAX_RECORD_BYTES = 64_000


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    text = resources.files("awf").joinpath("schemas/record.schema.json").read_text(encoding="utf-8")
    return Draft202012Validator(json.loads(text), format_checker=FormatChecker())


@dataclass(frozen=True)
class Record:
    actor: str
    created_at: datetime
    data: dict[str, Any]
    source: str = ""

    @property
    def type(self) -> str:
        return self.data["type"]

    @property
    def head_sha(self) -> str:
        return self.data["head_sha"]

    @property
    def base_sha(self) -> str | None:
        return self.data.get("base_sha")

    @property
    def status(self) -> str:
        return self.data["status"]

    @property
    def verdict(self) -> str | None:
        return self.data.get("verdict")

    @property
    def scope(self) -> frozenset[str]:
        return frozenset(self.data.get("scope") or [])

    def open_blocking(self) -> list[str]:
        """Blocking findings not closed (fixed, refuted, or accepted by authority)."""
        ids = {f["id"] for f in self.data.get("findings") or []
               if f["severity"] == "blocking" and f["disposition"] in ("open", "unresolved")}
        ids |= set(self.data.get("blocking_findings") or [])
        closed = {f["id"] for f in self.data.get("findings") or []
                  if f["disposition"] in ("fixed", "refuted", "accepted_risk")}
        return sorted(ids - closed)

    @property
    def counts_as_pass(self) -> bool:
        """Only a completed record with verdict pass and no open blocker is approval.

        Acknowledgments, timeouts, rate limits, declines and failed tools are not.
        """
        return self.status == "completed" and self.verdict == "pass" and not self.open_blocking()


@dataclass(frozen=True)
class ParseIssue:
    actor: str
    source: str
    message: str


@dataclass
class ParseResult:
    records: list[Record] = field(default_factory=list)
    issues: list[ParseIssue] = field(default_factory=list)


def validate(data: Any) -> list[str]:
    """Return schema errors (empty list = valid)."""
    if not isinstance(data, dict):
        return ["record must be a JSON object"]
    errors = sorted(_validator().iter_errors(data), key=lambda e: list(e.absolute_path))
    msgs = []
    for e in errors:
        where = "/".join(str(p) for p in e.absolute_path) or "(root)"
        msgs.append(f"{where}: {e.message}")
    # blocking_findings must refer to listed findings when both are present
    if not msgs and data.get("blocking_findings") and data.get("findings"):
        listed = {f["id"] for f in data["findings"]}
        missing = sorted(set(data["blocking_findings"]) - listed)
        if missing:
            msgs.append(f"blocking_findings not in findings: {missing}")
    return msgs


def parse_comment(body: str, actor: str, created_at: datetime, source: str = "") -> ParseResult:
    """Extract every awf-record block from one comment. Invalid blocks become issues."""
    result = ParseResult()
    for block in _FENCE.findall(body or ""):
        if len(block.encode("utf-8")) > MAX_RECORD_BYTES:
            result.issues.append(ParseIssue(actor, source, "record too large"))
            continue
        try:
            data = json.loads(block)
        except json.JSONDecodeError as exc:
            result.issues.append(ParseIssue(actor, source, f"not valid JSON: {exc.msg}"))
            continue
        errors = validate(data)
        if errors:
            result.issues.append(ParseIssue(actor, source, "; ".join(errors[:5])))
            continue
        result.records.append(Record(actor=actor, created_at=created_at, data=data, source=source))
    return result


def render(data: dict[str, Any]) -> str:
    """Render a record as a postable comment block."""
    return "```awf-record\n" + json.dumps(data, indent=2, sort_keys=False) + "\n```"
