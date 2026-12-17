"""Application configuration with conservative safety defaults."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings for a single Navya session.

    ``dry_run`` deliberately defaults to ``True``. Future live-mode support must
    require an explicit, visible opt-in at the CLI boundary.
    """

    data_dir: Path
    workspace_root: Path | None = None
    dry_run: bool = True
    max_steps: int = 8
    tool_timeout_seconds: float = 30.0
    max_retries: int = 1
    pause_timeout_seconds: float = 300.0
    history_retention_days: int = 30
    batch_approvals: bool = True  # one approval for several interactive/local steps

    def __post_init__(self) -> None:
        if self.max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        if self.tool_timeout_seconds <= 0:
            raise ValueError("tool_timeout_seconds must be greater than 0")
        if self.max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if self.history_retention_days < 1:
            raise ValueError("history_retention_days must be at least 1")
        if self.pause_timeout_seconds <= 0:
            raise ValueError("pause_timeout_seconds must be greater than 0")
        if self.workspace_root is None:
            object.__setattr__(
                self, "workspace_root", self.data_dir.resolve() / "workspace"
            )

    @classmethod
    def default(cls, base_dir: Path | None = None) -> Settings:
        """Create safe defaults rooted in the current project directory."""

        root = (base_dir or Path.cwd()).resolve()
        return cls(data_dir=root / "data")
