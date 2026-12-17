from __future__ import annotations

import os
from pathlib import Path

import pytest

from mcp_host.plugins.agents.mcp_endpoint import mcp_tool_name
from mcp_host.plugins.agents.policy import (
    AccessPolicy,
    check_paths,
    extract_paths,
    guess_kind,
    is_write,
    normalize_path,
)


def _policy(tmp_path: Path, **dirs: str) -> AccessPolicy:
    p = AccessPolicy()
    p.update(dirs=[{"path": str(tmp_path / name), "mode": mode} for name, mode in dirs.items()])
    return p


def test_extract_paths_claude_agy_and_generic() -> None:
    assert extract_paths("Read", {"file_path": "/a/b", "offset": 3}) == ["/a/b"]
    assert extract_paths("NotebookEdit", {"notebook_path": "/n.ipynb"}) == ["/n.ipynb"]
    assert extract_paths("write_file", {"Path": "/x", "Content": "/not/a/path", "Overwrite": True}) == ["/x"]
    assert set(extract_paths("list_dir", {"DirectoryPath": "/d", "SearchPath": "/s", "TargetFile": "/t"})) == {"/d", "/s", "/t"}
    assert extract_paths("custom", {"output_dir": "/o", "config_file": "/c", "url": "http://x"}) == ["/o", "/c"]
    assert extract_paths("Bash", {"command": "cat /etc/passwd"}) == []
    assert extract_paths("WebFetch", {"path": "https://example.com/x"}) == []


def test_write_classification() -> None:
    for name in ("Write", "Edit", "MultiEdit", "NotebookEdit", "write_file", "replace_file_content", "delete_file", "create_dir"):
        assert is_write(name), name
    for name in ("Read", "Glob", "Grep", "read_file", "view_file", "list_dir"):
        assert not is_write(name), name
    assert is_write("anything", kind="edit") and is_write("x", kind="move")
    assert not is_write("Write", kind="read")  # explicit ACP kind wins
    assert guess_kind("Write") == "edit" and guess_kind("run_command") == "execute"
    assert guess_kind("Read") == "read" and guess_kind("mystery") == "other"


def test_cwd_is_always_granted_read_write(tmp_path: Path) -> None:
    cwd = tmp_path / "work"
    policy = AccessPolicy()
    assert check_paths(policy, "Write", {"file_path": str(cwd / "a.txt")}, str(cwd)) == ""
    assert check_paths(policy, "Read", {"file_path": "sub/a.txt"}, str(cwd)) == ""  # relative -> cwd
    assert "outside" in check_paths(policy, "Read", {"file_path": str(tmp_path / "other" / "a")}, str(cwd))


def test_read_and_rw_dirs(tmp_path: Path) -> None:
    cwd = str(tmp_path / "work")
    policy = _policy(tmp_path, docs="read", out="rw")
    assert check_paths(policy, "Read", {"file_path": str(tmp_path / "docs" / "x.md")}, cwd) == ""
    assert "read-only" in check_paths(policy, "Edit", {"file_path": str(tmp_path / "docs" / "x.md")}, cwd)
    assert check_paths(policy, "Write", {"file_path": str(tmp_path / "out" / "y")}, cwd) == ""
    # ACP kind classifies tools whose names say nothing
    assert check_paths(policy, "tool", {"path": str(tmp_path / "docs" / "x")}, cwd, kind="delete") != ""
    # every path must pass
    assert check_paths(policy, "Read", {"path": str(tmp_path / "docs"), "file": str(tmp_path / "nope")}, cwd) != ""


def test_containment_is_not_a_prefix_match(tmp_path: Path) -> None:
    cwd = str(tmp_path / "work")
    assert check_paths(AccessPolicy(), "Read", {"file_path": str(tmp_path / "work2" / "a")}, cwd) != ""
    assert check_paths(AccessPolicy(), "Read", {"file_path": str(tmp_path / "work" / ".." / "work2" / "a")}, cwd) != ""


@pytest.mark.skipif(os.name != "nt", reason="case-insensitive paths are a Windows thing")
def test_windows_case_insensitive(tmp_path: Path) -> None:
    cwd = str(tmp_path / "Work")
    assert check_paths(AccessPolicy(), "Read", {"file_path": str(tmp_path / "WORK" / "a").upper()}, cwd) == ""
    assert normalize_path("A/B", "C:/x") == normalize_path("a/b", "c:/X")


def test_explicit_cwd_entry_can_downgrade_to_read(tmp_path: Path) -> None:
    cwd = tmp_path / "work"
    policy = AccessPolicy()
    policy.update(dirs=[{"path": str(cwd), "mode": "read"}])
    assert check_paths(policy, "Write", {"file_path": str(cwd / "a")}, str(cwd)) != ""
    assert check_paths(policy, "Read", {"file_path": str(cwd / "a")}, str(cwd)) == ""


def test_policy_roundtrip_and_validation(tmp_path: Path) -> None:
    policy = AccessPolicy()
    policy.update(tools=["demo.*", "demo.*", " x.y "], dirs=[str(tmp_path)], approval_mode="allow_reads")
    assert policy.tools == ["demo.*", "x.y"]
    assert AccessPolicy.from_dict(policy.to_dict()).to_dict() == policy.to_dict()
    assert policy.tool_granted("demo.echo") and policy.tool_granted("x.y") and not policy.tool_granted("x.z")
    before = policy.to_dict()
    for bad in ({"approval_mode": "bogus"}, {"dirs": [{"path": "x", "mode": "execute"}]}, {"tools": [1]}):
        with pytest.raises(ValueError):
            policy.update(**bad)
        assert policy.to_dict() == before  # nothing half-applied


def test_mcp_tool_names_are_safe_and_short() -> None:
    assert mcp_tool_name("datetime", "now") == "datetime_now"
    assert mcp_tool_name("SamsungA53", "accessibility/health") == "SamsungA53_accessibility_health"
    long = mcp_tool_name("plugin", "x" * 80)
    assert len(long) <= 50 and long == mcp_tool_name("plugin", "x" * 80)
    assert long != mcp_tool_name("plugin", "x" * 81)
    import re

    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", mcp_tool_name("we.ird plugin", "cap:é"))
