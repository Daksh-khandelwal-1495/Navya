from __future__ import annotations

from pathlib import Path

import pytest

from navya.config import Settings


def test_defaults_are_safe_and_local(tmp_path: Path) -> None:
    settings = Settings.default(tmp_path)

    assert settings.dry_run is True
    assert settings.max_steps == 8
    assert settings.tool_timeout_seconds == 30.0
    assert settings.data_dir == tmp_path.resolve() / "data"
    assert settings.workspace_root == tmp_path.resolve() / "data" / "workspace"


@pytest.mark.parametrize("max_steps, timeout", [(0, 30), (8, 0)])
def test_invalid_limits_are_rejected(
    tmp_path: Path, max_steps: int, timeout: float
) -> None:
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, max_steps=max_steps, tool_timeout_seconds=timeout)
