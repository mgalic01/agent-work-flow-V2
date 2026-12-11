from __future__ import annotations

import json

import pytest

from awf import tasks
from tests.conftest import HEAD


def task_text(**over):
    d = {"sha": HEAD, "commands": ["python -c 'print(1)' > out/a.txt"], "outputs": ["out/a.txt"],
         "timeout_minutes": 30, "goal": "g", "stop_conditions": "stop on error"}
    d.update(over)
    return "# Task\n```awf-task\n" + json.dumps(d) + "\n```\n"


def test_parse_valid():
    t = tasks.parse_task(task_text())
    assert t.sha == HEAD and t.outputs == ("out/a.txt",) and t.timeout_minutes == 30


@pytest.mark.parametrize("over, msg", [
    ({"sha": "main"}, "40-character"),
    ({"commands": []}, "commands"),
    ({"commands": ["  "]}, "commands"),
    ({"outputs": ["../etc/passwd"]}, "relative"),
    ({"outputs": ["/abs"]}, "relative"),
    ({"outputs": [".git/config"]}, "relative"),
    ({"timeout_minutes": 999}, "timeout"),
    ({"timeout_minutes": "5"}, "timeout"),
    ({"goal": ""}, "goal"),
    ({"surprise": 1}, "unknown"),
])
def test_parse_rejects(over, msg):
    with pytest.raises(tasks.TaskError, match=msg):
        tasks.parse_task(task_text(**over))


def test_parse_block_count_and_json():
    with pytest.raises(tasks.TaskError, match="exactly one"):
        tasks.parse_task("no block")
    with pytest.raises(tasks.TaskError, match="exactly one"):
        tasks.parse_task(task_text() + task_text())
    with pytest.raises(tasks.TaskError, match="JSON"):
        tasks.parse_task("```awf-task\n{bad\n```")
    with pytest.raises(tasks.TaskError, match="object"):
        tasks.parse_task("```awf-task\n[1]\n```")


def test_manifest_and_verify(tmp_path):
    t = tasks.parse_task(task_text())
    with pytest.raises(tasks.TaskError, match="missing"):
        tasks.manifest(t, tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "a.txt").write_text("1\n")
    m = tasks.manifest(t, tmp_path)
    assert tasks.verify(t, tmp_path, m) == []
    (tmp_path / "out" / "extra.bin").write_text("x")
    assert any("undeclared" in p for p in tasks.verify(t, tmp_path, m))
    (tmp_path / "out" / "extra.bin").unlink()
    (tmp_path / "out" / "a.txt").write_text("tampered\n")
    assert any("hash mismatch" in p for p in tasks.verify(t, tmp_path, m))
    assert any("manifest names" in p for p in tasks.verify(t, tmp_path, {}))
    (tmp_path / "out" / "a.txt").unlink()
    assert any("missing" in p for p in tasks.verify(t, tmp_path, m))


def test_manifest_rejects_symlink(tmp_path):
    t = tasks.parse_task(task_text())
    (tmp_path / "out").mkdir()
    (tmp_path / "secret").write_text("s")
    (tmp_path / "out" / "a.txt").symlink_to(tmp_path / "secret")
    with pytest.raises(tasks.TaskError):
        tasks.manifest(t, tmp_path)


def test_manifest_rejects_symlinked_parent_and_escape(tmp_path):
    t = tasks.parse_task(task_text())
    elsewhere = tmp_path.parent / (tmp_path.name + "-other")
    elsewhere.mkdir()
    (elsewhere / "a.txt").write_text("x")
    (tmp_path / "out").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(tasks.TaskError):
        tasks.manifest(t, tmp_path)


def test_task_cli(tmp_path, capsys, monkeypatch):
    from awf import cli
    monkeypatch.chdir(tmp_path)
    (tmp_path / "t.md").write_text(task_text())
    assert cli.main(["task", "check", "t.md"]) == 0
    root = tmp_path / "task-output"
    (root / "out").mkdir(parents=True)
    (root / "out" / "a.txt").write_text("1")
    assert cli.main(["task", "manifest", "t.md"]) == 0
    assert cli.main(["task", "verify", "t.md"]) == 0
    (root / "out" / "a.txt").write_text("2")
    assert cli.main(["task", "verify", "t.md"]) == 1
    (tmp_path / "bad.md").write_text("nothing")
    assert cli.main(["task", "check", "bad.md"]) == 1
    capsys.readouterr()
