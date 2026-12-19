from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from navya.audit import AuditLogger
from navya.config import Settings
from navya.policy import PolicyEngine
from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel


class MessageArguments(BaseModel):
    message: str


@pytest.fixture
def runtime_factory(tmp_path: Path):
    def factory(
        *,
        dry_run: bool = True,
        max_steps: int = 8,
        timeout: float = 0.2,
        max_retries: int = 0,
        pause_timeout: float = 1.0,
    ):
        settings = Settings(
            data_dir=tmp_path / "data",
            dry_run=dry_run,
            max_steps=max_steps,
            tool_timeout_seconds=timeout,
            max_retries=max_retries,
            pause_timeout_seconds=pause_timeout,
        )
        return (
            settings,
            ToolRegistry(),
            PolicyEngine(),
            AuditLogger(settings.data_dir / "audit.jsonl"),
        )

    return factory


def definition(
    name: str = "test.echo",
    risk: RiskLevel = RiskLevel.READ_ONLY,
    handler: Any | None = None,
    timeout_seconds: float | None = None,
    verifier: Any | None = None,
) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description="test tool",
        input_model=MessageArguments,
        risk=risk,
        handler=handler or (lambda arguments: {"message": arguments.message}),
        timeout_seconds=timeout_seconds,
        verifier=verifier,
    )


@pytest.fixture(autouse=True)
def no_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Keep the developer's real .env, API keys and NAVYA_* settings out of tests."""

    import os

    for name in [n for n in os.environ if n.startswith("NAVYA_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("NAVYA_ENV_FILE", str(tmp_path_factory.getbasetemp() / "no.env"))
    monkeypatch.setenv("NAVYA_TAKEOVER", "0")  # never react to the developer's real mouse


@pytest.fixture(autouse=True)
def offline_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests offline: every hostname resolves to a public address."""

    from navya.tools import browser

    monkeypatch.setattr(browser, "system_resolver", lambda _host: ["93.184.216.34"], raising=False)


@pytest.fixture(autouse=True)
def _no_welcome(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first-run welcome only opens in the tests that ask for it."""

    monkeypatch.setenv("NAVYA_WELCOME", "0")
