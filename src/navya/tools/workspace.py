"""Workspace-confined text-file operations for Navya's MVP."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

_MAX_DEPTH = 4
_MAX_ENTRIES = 300
_MAX_MATCHES = 20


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


class CreateFolderArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relative_path: str = Field(min_length=1, max_length=1_024)


class TransferArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=1_024)
    destination: str = Field(min_length=1, max_length=1_024)


class SearchTextArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=200)


class OpenFolderArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder: str = Field(default="", max_length=1_024)


class WorkspaceService:
    """Performs small, canonical-path-confined text-file operations."""

    allowed_extensions = frozenset({".md", ".txt"})

    def __init__(self, root: Path, max_file_bytes: int = 1_000_000) -> None:
        if max_file_bytes < 1:
            raise ValueError("max_file_bytes must be at least 1")
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = max_file_bytes
        self.journal: Any = None  # navya.undo.UndoJournal: records changes so they can be undone

    def _journal(self, op: str, path: str, origin: str = "") -> None:
        if self.journal is not None:
            try:
                self.journal.record(op, path, origin)
            except OSError:
                pass  # the change happened; only its undo record is missing

    def list_files(self, _arguments: ListFilesArguments | None = None) -> dict[str, list[str]]:
        """List allowed text files and folders, a few levels deep, never following links."""

        files: list[str] = []
        folders: list[str] = []

        def walk(folder: Path, depth: int) -> None:
            for path in sorted(folder.iterdir()):
                if len(files) + len(folders) >= _MAX_ENTRIES or path.is_symlink():
                    continue
                relative = path.relative_to(self.root).as_posix()
                if path.is_dir():
                    folders.append(relative)
                    if depth < _MAX_DEPTH:
                        walk(path, depth + 1)
                elif path.is_file() and path.suffix.lower() in self.allowed_extensions:
                    files.append(relative)

        walk(self.root, 1)
        return {"files": sorted(files), "folders": sorted(folders)}

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _existing_file(self, relative_path: str) -> Path:
        path = self._resolve_supported_path(relative_path)
        if not path.is_file() or path.is_symlink():
            raise WorkspaceAccessError(f"No such workspace file: {relative_path}")
        if path.stat().st_size > self.max_file_bytes:
            raise WorkspaceAccessError("File exceeds the configured maximum size.")
        return path

    def attachment(self, relative_path: str, max_bytes: int = 64 * 1024 * 1024) -> Path:
        """An existing workspace file of any type, to send as an attachment."""

        path = self._resolve(relative_path)
        if not path.is_file() or path.is_symlink():
            raise WorkspaceAccessError(f"No such workspace file: {relative_path}")
        if path.stat().st_size > max_bytes:
            raise WorkspaceAccessError("File is too large to send.")
        return path

    def _new_target(self, source: Path, destination: str) -> Path:
        target = self._resolve(destination)
        if target.is_dir():
            target = target / source.name
        target = self._resolve_supported_path(self._relative(target))
        if target.exists() or target.is_symlink():
            raise WorkspaceAccessError(f"{self._relative(target)} already exists; overwrite is disabled.")
        if not target.parent.is_dir():
            raise WorkspaceAccessError("Destination folder does not exist in the workspace.")
        return target

    def create_folder(self, relative_path: str) -> dict[str, str]:
        """Create one new folder whose parent already exists."""

        path = self._resolve(relative_path)
        relative = self._relative(path)
        if path == self.root or len(Path(relative).parts) > _MAX_DEPTH:
            raise WorkspaceAccessError(f"Folders may be at most {_MAX_DEPTH} levels deep.")
        if path.exists():
            raise WorkspaceAccessError(f"{relative} already exists.")
        try:
            path.mkdir(parents=False)
        except FileNotFoundError as exc:
            raise WorkspaceAccessError("Create the parent folder first.") from exc
        self._journal("folder", relative)
        return {"folder": relative}

    def copy_file(self, source: str, destination: str) -> dict[str, str]:
        """Copy a text file to a new name or into a folder; never overwrites."""

        origin = self._existing_file(source)
        target = self._new_target(origin, destination)
        with target.open("xb") as stream:
            stream.write(origin.read_bytes())
        self._journal("copied", self._relative(target))
        return {"copied": self._relative(origin), "to": self._relative(target)}

    def move_file(self, source: str, destination: str) -> dict[str, str]:
        """Rename or move a text file inside the workspace; never overwrites."""

        origin = self._existing_file(source)
        target = self._new_target(origin, destination)
        origin.rename(target)
        self._journal("moved", self._relative(target), self._relative(origin))
        return {"moved": self._relative(origin), "to": self._relative(target)}

    def search_text(self, query: str) -> dict[str, list[dict[str, Any]]]:
        """Find lines containing ``query`` (any case) in workspace text files."""

        needle = query.casefold()
        matches: list[dict[str, Any]] = []
        for relative in self.list_files()["files"]:
            path = self.root / relative
            if path.stat().st_size > self.max_file_bytes:
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except UnicodeDecodeError:
                continue
            for number, line in enumerate(lines, start=1):
                if needle in line.casefold():
                    matches.append({"path": relative, "line": number, "text": line.strip()[:200]})
                    if len(matches) >= _MAX_MATCHES:
                        return {"matches": matches}
        return {"matches": matches}

    def folder_path(self, folder: str) -> Path:
        """A folder inside the workspace (the root when empty)."""

        path = self._resolve(folder) if folder.strip() else self.root
        names_for_root = {".", "/", "\\", "root", "workspace", "my workspace", "the workspace",
                          "workspace folder", "my workspace folder", "the workspace folder"}
        if not path.is_dir() and folder.strip().casefold() in names_for_root:
            path = self.root
        if not path.is_dir():
            raise WorkspaceAccessError(f"No such workspace folder: {folder}")
        return path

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
        self._journal("created", path.relative_to(self.root).as_posix())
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

    def exists(path: str) -> bool:
        return (service.root / path).exists()

    registry.register(
        ToolDefinition(
            name="workspace.search_text",
            description="Find lines containing some text in the workspace's text files.",
            input_model=SearchTextArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda a: service.search_text(SearchTextArguments.model_validate(a).query),
        )
    )
    registry.register(
        ToolDefinition(
            name="workspace.create_folder",
            description="Create a new folder in the workspace.",
            input_model=CreateFolderArguments,
            risk=RiskLevel.LOCAL_WRITE,
            handler=lambda a: service.create_folder(
                CreateFolderArguments.model_validate(a).relative_path
            ),
            verifier=lambda _a, data: (service.root / str(data["folder"])).is_dir(),
        )
    )
    registry.register(
        ToolDefinition(
            name="workspace.copy_file",
            description="Copy a text file to a new name or into a folder (never overwrites).",
            input_model=TransferArguments,
            risk=RiskLevel.LOCAL_WRITE,
            handler=lambda a: service.copy_file(
                TransferArguments.model_validate(a).source,
                TransferArguments.model_validate(a).destination,
            ),
            verifier=lambda _a, data: exists(str(data["to"])) and exists(str(data["copied"])),
        )
    )
    registry.register(
        ToolDefinition(
            name="workspace.move_file",
            description="Rename a text file or move it into a folder (never overwrites).",
            input_model=TransferArguments,
            risk=RiskLevel.LOCAL_WRITE,
            handler=lambda a: service.move_file(
                TransferArguments.model_validate(a).source,
                TransferArguments.model_validate(a).destination,
            ),
            verifier=lambda _a, data: exists(str(data["to"])) and not exists(str(data["moved"])),
        )
    )


def explorer_opener(path: Path) -> None:
    """Show a folder in File Explorer (argument list, no shell)."""

    subprocess.Popen(["explorer.exe", str(path)], shell=False)


def register_folder_opener(
    registry: ToolRegistry,
    service: WorkspaceService,
    opener: Callable[[Path], Any] = explorer_opener,
) -> None:
    """Register ``workspace.open_in_explorer``: shows a workspace folder, nothing else.

    Navya does not click or type in File Explorer; it is not an allowlisted app.
    """

    def open_folder(arguments: BaseModel) -> dict[str, str]:
        path = service.folder_path(OpenFolderArguments.model_validate(arguments).folder)
        opener(path)
        return {"opened": service._relative(path) or "."}

    registry.register(
        ToolDefinition(
            name="workspace.open_in_explorer",
            description="Show the workspace (or one of its folders) in File Explorer.",
            input_model=OpenFolderArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=open_folder,
        )
    )
