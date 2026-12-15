from __future__ import annotations

from datetime import datetime

from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.system import register_system_tools


def test_time_tool_is_read_only_and_returns_utc_iso() -> None:
    registry = ToolRegistry()
    register_system_tools(registry, now=lambda: datetime(2026, 1, 2, 3, 4, 5))
    tool = registry.get("system.time")
    assert tool.risk is RiskLevel.READ_ONLY
    data = tool.handler(registry.validate_arguments("system.time", {}))
    assert data == {"utc": "2026-01-02T03:04:05"}
