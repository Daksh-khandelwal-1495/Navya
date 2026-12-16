from __future__ import annotations

import os
from pathlib import Path

import pytest

from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.workspace import (
    WorkspaceAccessError,
    WorkspaceService,
    register_folder_opener,
    register_workspace_tools,
)


@pytest.fixture
def ws(tmp_path: Path) -> WorkspaceService:
    service = WorkspaceService(tmp_path / "ws")
    (service.root / "notes.md").write_text("Budget approved at 4000\nPriya owns slides\n")
    (service.root / "a.txt").write_text("hello\n")
    return service


def test_listing_includes_folders_and_nested_files(ws: WorkspaceService) -> None:
    (ws.root / "reports").mkdir()
    (ws.root / "reports" / "q1.md").write_text("x")
    (ws.root / "image.png").write_bytes(b"x")
    assert ws.list_files() == {
        "files": ["a.txt", "notes.md", "reports/q1.md"],
        "folders": ["reports"],
    }


def test_create_folder_once_and_only_inside(ws: WorkspaceService) -> None:
    assert ws.create_folder("reports") == {"folder": "reports"}
    assert (ws.root / "reports").is_dir()
    with pytest.raises(WorkspaceAccessError):
        ws.create_folder("reports")
    for bad in ("../out", "C:/Windows/x", "a/b/c/d/e"):
        with pytest.raises(WorkspaceAccessError):
            ws.create_folder(bad)


def test_copy_never_overwrites_and_keeps_the_original(ws: WorkspaceService) -> None:
    ws.create_folder("archive")
    assert ws.copy_file("notes.md", "archive/notes.md") == {
        "copied": "notes.md", "to": "archive/notes.md"
    }
    assert (ws.root / "notes.md").exists()
    assert (ws.root / "archive" / "notes.md").read_text() == (ws.root / "notes.md").read_text()
    with pytest.raises(WorkspaceAccessError, match="exists"):
        ws.copy_file("a.txt", "archive/notes.md")


def test_copy_into_a_folder_keeps_the_name(ws: WorkspaceService) -> None:
    ws.create_folder("archive")
    assert ws.copy_file("a.txt", "archive")["to"] == "archive/a.txt"


def test_move_renames_without_overwriting(ws: WorkspaceService) -> None:
    assert ws.move_file("a.txt", "b.txt") == {"moved": "a.txt", "to": "b.txt"}
    assert not (ws.root / "a.txt").exists() and (ws.root / "b.txt").exists()
    with pytest.raises(WorkspaceAccessError, match="exists"):
        ws.move_file("b.txt", "notes.md")
    with pytest.raises(WorkspaceAccessError):
        ws.move_file("b.txt", "../b.txt")
    with pytest.raises(WorkspaceAccessError):
        ws.move_file("b.txt", "b.exe")


def test_search_finds_lines_case_insensitively(ws: WorkspaceService) -> None:
    assert ws.search_text("budget") == {
        "matches": [{"path": "notes.md", "line": 1, "text": "Budget approved at 4000"}]
    }
    assert ws.search_text("nothing here") == {"matches": []}


@pytest.mark.skipif(os.name != "nt", reason="symlinks need Windows developer mode")
def test_listing_skips_links_that_escape(ws: WorkspaceService, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s")
    try:
        (ws.root / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    assert "link/secret.txt" not in ws.list_files()["files"]


def test_tool_risks(ws: WorkspaceService) -> None:
    registry = ToolRegistry()
    register_workspace_tools(registry, ws)
    opened: list[Path] = []
    register_folder_opener(registry, ws, opener=opened.append)
    risks = {name: registry.get(name).risk for name in registry.names()}
    assert risks["workspace.search_text"] is RiskLevel.READ_ONLY
    for name in ("workspace.create_folder", "workspace.copy_file", "workspace.move_file"):
        assert risks[name] is RiskLevel.LOCAL_WRITE
    assert risks["workspace.open_in_explorer"] is RiskLevel.INTERACTIVE
    tool = registry.get("workspace.open_in_explorer")
    tool.handler(registry.validate_arguments("workspace.open_in_explorer", {}))
    assert opened == [ws.root]
    with pytest.raises(WorkspaceAccessError):
        tool.handler(registry.validate_arguments("workspace.open_in_explorer", {"folder": ".."}))
