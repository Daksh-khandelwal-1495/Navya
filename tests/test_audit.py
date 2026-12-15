from __future__ import annotations

import json
from uuid import uuid4

from navya.audit import AuditLogger, redact
from navya.schemas import AuditEvent


def test_redaction_removes_secret_values_recursively() -> None:
    value = {"token": "abc", "nested": {"password": "hidden", "value": "kept"}}

    assert redact(value) == {
        "token": "[REDACTED]",
        "nested": {"password": "[REDACTED]", "value": "kept"},
    }


def test_audit_logger_writes_sanitized_jsonl(tmp_path) -> None:
    path = tmp_path / "audit" / "events.jsonl"
    event = AuditEvent(
        task_id=uuid4(),
        tool_name="test.echo",
        arguments={"authorization": "Bearer private", "message": "safe"},
        decision="allowed",
        outcome="completed",
        message="done",
    )

    AuditLogger(path).log(event)

    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["arguments"] == {"authorization": "[REDACTED]", "message": "safe"}
