"""Load settings such as API keys from a local ``.env`` file.

Values already set in the environment win. The file is git-ignored and its
values are never printed or logged.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping
from pathlib import Path


def default_env_path() -> Path:
    """``NAVYA_ENV_FILE`` if set, else ``.env`` in the current folder."""

    return Path(os.environ.get("NAVYA_ENV_FILE") or Path.cwd() / ".env")


def load_env_file(
    path: Path | None = None, environ: MutableMapping[str, str] | None = None
) -> list[str]:
    """Copy ``KEY=value`` lines into the environment; returns the names set."""

    target = os.environ if environ is None else environ
    path = path or default_env_path()
    if not path.is_file():
        return []
    loaded: list[str] = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key and value and not target.get(key):
            target[key] = value
            loaded.append(key)
    return loaded
