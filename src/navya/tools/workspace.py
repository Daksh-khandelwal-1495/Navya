"""Workspace-confined text-file operations for Navya's MVP."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel


class WorkspaceAccessError(ValueError):
    """Raised when a workspace operation falls outside its safe contract."""


class ListFilesArguments(BaseModel):
    """Typed input for listing configured workspace text files."""

    model_config = ConfigDict(extra="forbid")


class ReadTextFileArguments(BaseModel):
    """Typed input for reading one workspace-confined text file."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str = Field(min_length=1, max_length=1_024)


class CreateTextFileArguments(ReadTextFileArguments):
    """Typed input for creating a new workspace-confined text file."""

    content: str = Field(max_length=1_000_000)


class WorkspaceService:
    """Performs small, canonical-path-confined text-file operations."""

    allowed_extensions = frozenset({".md", ".txt"})

    def __init__(self, root: Path, max_file_bytes: int = 1_000_000) -> None:
        if max_file_bytes < 1:
            raise ValueError("max_file_bytes must be at least 1")
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = max_file_bytes

    def list_files(
        self, _arguments: ListFilesArguments | None = None
    ) -> dict[str, list[str]]:
        """List direct, allowed text files without following escaped symlinks."""

        files: list[str] = []
        for path in self.root.iterdir():
            try:
                resolved = self._resolve(path.name)
            except WorkspaceAccessError:
                continue
            if (
                resolved.is_file()
                and resolved.suffix.lower() in self.allowed_extensions
            ):
                files.append(resolved.relative_to(self.root).as_posix())
        return {"files": sorted(files)}

    def read_text_file(self, arguments: ReadTextFileArguments) -> dict[str, str]:
        """Read one allowed UTF-8 text file after validating its canonical path."""

        path = self._resolve_supported_path(arguments.relative_path)
        if not path.is_file():
            raise WorkspaceAccessError("Requested workspace file does not exist.")
        if path.stat().st_size > self.max_file_bytes:
            raise WorkspaceAccessError("File exceeds the configured maximum size.")
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceAccessError(
                "Workspace file is not valid UTF-8 text."
            ) from exc
        return {"path": path.relative_to(self.root).as_posix(), "content": content}

    def create_text_file(
        self, arguments: CreateTextFileArguments
    ) -> dict[str, int | str]:
        """Create one new, allowed UTF-8 text file without overwriting a target."""

        path = self._resolve_supported_path(arguments.relative_path)
        content_bytes = arguments.content.encode("utf-8")
        if len(content_bytes) > self.max_file_bytes:
            raise WorkspaceAccessError("File exceeds the configured maximum size.")
        if path.exists() or path.is_symlink():
            raise WorkspaceAccessError(
                "Workspace file already exists; overwrite is disabled."
            )
        if not path.parent.is_dir():
            raise WorkspaceAccessError(
                "Parent directory does not exist in the workspace."
            )
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(arguments.content)
        except FileExistsError as exc:
            raise WorkspaceAccessError(
                "Workspace file already exists; overwrite is disabled."
            ) from exc
        return {
            "path": path.relative_to(self.root).as_posix(),
            "bytes_written": len(content_bytes),
        }

    def _resolve_supported_path(self, relative_path: str) -> Path:
        path = self._resolve(relative_path)
        if path.suffix.lower() not in self.allowed_extensions:
            raise WorkspaceAccessError(
                "Unsupported file type; only .txt and .md files are allowed."
            )
        return path

    def _resolve(self, relative_path: str) -> Path:
        requested = Path(relative_path)
        if requested.is_absolute():
            raise WorkspaceAccessError("Workspace paths must be relative.")
        resolved = (self.root / requested).resolve(strict=False)
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise WorkspaceAccessError(
                "Path escapes the configured workspace."
            ) from exc
        return resolved


def register_workspace_tools(registry: ToolRegistry, service: WorkspaceService) -> None:
    """Register the workspace's typed operations with the closed tool registry."""

    registry.register(
        ToolDefinition(
            name="workspace.list_files",
            description="List allowed text files in the configured workspace.",
            input_model=ListFilesArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda _arguments: service.list_files(),
        )
    )
    registry.register(
        ToolDefinition(
            name="workspace.read_text_file",
            description="Read one allowed UTF-8 text file from the configured workspace.",
            input_model=ReadTextFileArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda arguments: service.read_text_file(
                ReadTextFileArguments.model_validate(arguments)
            ),
        )
    )
    registry.register(
        ToolDefinition(
            name="workspace.create_text_file",
            description="Create one new allowed text file in the configured workspace.",
            input_model=CreateTextFileArguments,
            risk=RiskLevel.LOCAL_WRITE,
            handler=lambda arguments: service.create_text_file(
                CreateTextFileArguments.model_validate(arguments)
            ),
            verifier=lambda _arguments, data: (service.root / str(data["path"])).is_file()
            and (service.root / str(data["path"])).stat().st_size == data["bytes_written"],
        )
    )
