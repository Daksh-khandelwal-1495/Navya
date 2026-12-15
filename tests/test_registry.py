from __future__ import annotations

import pytest
from pydantic import ValidationError

from navya.registry import ToolRegistry, UnknownToolError

from .conftest import definition


def test_registry_validates_arguments_before_execution() -> None:
    registry = ToolRegistry()
    registry.register(definition())

    validated = registry.validate_arguments("test.echo", {"message": "hello"})

    assert validated.message == "hello"
    with pytest.raises(ValidationError):
        registry.validate_arguments("test.echo", {"missing": "message"})


def test_registry_rejects_unknown_and_duplicate_tools() -> None:
    registry = ToolRegistry()
    registry.register(definition())

    with pytest.raises(UnknownToolError):
        registry.get("missing.tool")
    with pytest.raises(ValueError, match="already registered"):
        registry.register(definition())
