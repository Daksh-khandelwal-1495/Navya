from __future__ import annotations

from pathlib import Path

import pytest

from navya.controller import TaskController
from navya.schemas import TaskPlan, TaskState, ToolCall
from navya.tools.workspace import (
    CreateTextFileArguments,
    ListFilesArguments,
    ReadTextFileArguments,
    WorkspaceAccessError,
    WorkspaceService,
    register_workspace_tools,
)


@pytest.fixture
def workspace(tmp_path: Path) -> WorkspaceService:
    return WorkspaceService(tmp_path / "workspace", max_file_bytes=32)


def test_create_read_and_list_a_new_text_file(workspace: WorkspaceService) -> None:
    created = workspace.create_text_file(
        CreateTextFileArguments(
            relative_path="meeting_notes.txt", content="Review milestones"
        )
    )

    assert created == {"path": "meeting_notes.txt", "bytes_written": 17}
    assert workspace.list_files() == {"files": ["meeting_notes.txt"], "folders": []}
    assert workspace.read_text_file(
        ReadTextFileArguments(relative_path="meeting_notes.txt")
    ) == {
        "path": "meeting_notes.txt",
        "content": "Review milestones",
    }


@pytest.mark.parametrize("path", ["../outside.txt", "nested/../../outside.txt"])
def test_path_traversal_is_rejected(workspace: WorkspaceService, path: str) -> None:
    with pytest.raises(WorkspaceAccessError, match="workspace"):
        workspace.create_text_file(
            CreateTextFileArguments(relative_path=path, content="blocked")
        )


def test_absolute_paths_are_rejected(
    workspace: WorkspaceService, tmp_path: Path
) -> None:
    absolute_path = (tmp_path / "outside.txt").resolve()

    with pytest.raises(WorkspaceAccessError, match="relative"):
        workspace.read_text_file(
            ReadTextFileArguments(relative_path=str(absolute_path))
        )


def test_symlink_escape_is_rejected(
    workspace: WorkspaceService, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    link = workspace.root / "escape.txt"
    try:
        link.symlink_to(outside)
    except OSError as error:
        pytest.skip(f"Symlinks are unavailable in this test environment: {error}")

    with pytest.raises(WorkspaceAccessError, match="workspace"):
        workspace.read_text_file(ReadTextFileArguments(relative_path="escape.txt"))


def test_oversized_file_is_rejected(workspace: WorkspaceService) -> None:
    (workspace.root / "large.txt").write_text("x" * 33, encoding="utf-8")

    with pytest.raises(WorkspaceAccessError, match="maximum size"):
        workspace.read_text_file(ReadTextFileArguments(relative_path="large.txt"))


def test_existing_file_is_never_overwritten(workspace: WorkspaceService) -> None:
    (workspace.root / "notes.txt").write_text("original", encoding="utf-8")

    with pytest.raises(WorkspaceAccessError, match="already exists"):
        workspace.create_text_file(
            CreateTextFileArguments(relative_path="notes.txt", content="replacement")
        )

    assert (workspace.root / "notes.txt").read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("path", ["program.exe", "archive.zip", "no_extension"])
def test_unsupported_file_types_are_rejected(
    workspace: WorkspaceService, path: str
) -> None:
    with pytest.raises(WorkspaceAccessError, match="Unsupported"):
        workspace.create_text_file(
            CreateTextFileArguments(relative_path=path, content="blocked")
        )


def test_workspace_tools_register_with_typed_names(workspace: WorkspaceService) -> None:
    from navya.registry import ToolRegistry

    registry = ToolRegistry()
    register_workspace_tools(registry, workspace)

    assert registry.names() == (
        "workspace.list_files",
        "workspace.read_text_file",
        "workspace.create_text_file",
        "workspace.search_text",
        "workspace.create_folder",
        "workspace.copy_file",
        "workspace.move_file",
    )
    assert isinstance(
        registry.validate_arguments("workspace.list_files", {}), ListFilesArguments
    )
    assert registry.get("workspace.create_text_file").side_effecting is True


def test_controller_runs_workspace_list_as_read_only(
    workspace: WorkspaceService, runtime_factory
) -> None:
    settings, registry, policy, audit = runtime_factory()
    register_workspace_tools(registry, workspace)
    plan = TaskPlan(
        goal="List workspace files",
        summary="Read the configured workspace.",
        steps=[
            ToolCall(name="workspace.list_files", expected_outcome="Files are listed.")
        ],
    )

    result = TaskController(settings, registry, policy, audit).run(plan)

    assert result.state is TaskState.COMPLETED
    assert result.results[0].data == {"files": [], "folders": []}
