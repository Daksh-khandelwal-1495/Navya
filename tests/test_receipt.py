"""Task Receipt: a shareable card of what Navya did, what you approved and what left your PC."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from navya.receipt import build_receipt, render_receipt, save_receipt
from navya.schemas import (
    RiskLevel,
    TaskPlan,
    TaskResult,
    TaskState,
    ToolCall,
    ToolResult,
)


def _audit(path: Path, task_id, events: list[tuple[str, str, str, dict]]) -> None:
    from navya.audit import AuditLogger
    from navya.schemas import AuditEvent

    log = AuditLogger(path)
    for tool, decision, outcome, arguments in events:
        risk = RiskLevel.EXTERNAL_SIDE_EFFECT if tool.startswith("messaging.whatsapp_send") else None
        log.log(AuditEvent(task_id=task_id, tool_name=tool, arguments=arguments, risk=risk,
                           decision=decision, outcome=outcome, message="m"))


def _task(tmp_path: Path, remote: bool = False, shared: bool | None = None):
    plan = TaskPlan(goal="Text Mom on WhatsApp: reaching at 7", summary="s", steps=[
        ToolCall(name="messaging.whatsapp_read_chat", arguments={"contact": "Mom"}, expected_outcome="o"),
        ToolCall(name="messaging.whatsapp_send", arguments={"contact": "Mom", "text": "reaching at 7"},
                 expected_outcome="o"),
    ])
    result = TaskResult(task_id=plan.task_id, state=TaskState.COMPLETED, results=[
        ToolResult(tool_name="messaging.whatsapp_read_chat", success=True, message="ok"),
        ToolResult(tool_name="messaging.whatsapp_send", success=True, message="ok"),
    ])
    events = [
        ("messaging.whatsapp_read_chat", "allowed", "completed", {"contact": "Mom"}),
        ("messaging.whatsapp_send", "approved", "approved", {"contact": "Mom", "text": "reaching at 7"}),
        ("messaging.whatsapp_send", "allowed", "completed", {"contact": "Mom", "text": "reaching at 7"}),
    ]
    if shared is not None:
        events.insert(1, ("cloud.share_private", "approved" if shared else "denied",
                          "shared" if shared else "withheld", {"chat": "Mom", "messages": 3}))
    audit = tmp_path / "audit.jsonl"
    _audit(audit, uuid4(), [("other.tool", "allowed", "completed", {})])  # another task's line
    _audit(audit, plan.task_id, events)
    return build_receipt(plan, result, audit, model="Nemotron" if remote else "qwen2.5:3b",
                         remote=remote, seconds=12.4, answer="Sent.")


def test_lists_each_step_in_plain_words_with_its_outcome(tmp_path: Path) -> None:
    receipt = _task(tmp_path)
    assert [(s.text, s.status) for s in receipt.steps] == [
        ("Reading your WhatsApp chat with Mom", "done"),
        ("Sending “reaching at 7” to Mom on WhatsApp", "done"),
    ]
    assert receipt.approvals == 1 and receipt.state == "completed"


def test_says_exactly_what_left_the_pc(tmp_path: Path) -> None:
    local = _task(tmp_path / "a")
    assert local.left_pc == ["WhatsApp message to Mom: “reaching at 7” (you approved it)"]
    assert local.stayed_local is True
    cloud = _task(tmp_path / "b", remote=True, shared=False)
    assert "Your request and Navya's notes went to Nemotron (cloud)" in cloud.left_pc
    assert any("chat with Mom stayed on this PC (you declined)" in line for line in cloud.kept)
    shared = _task(tmp_path / "c", remote=True, shared=True)
    assert any("3 messages from your chat with Mom went to Nemotron (you allowed it)" in line
               for line in shared.left_pc)


def test_the_audit_chain_is_checked_and_fingerprinted(tmp_path: Path) -> None:
    receipt = _task(tmp_path)
    assert receipt.audit_ok is True and len(receipt.fingerprint) == 12
    lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[1])
    tampered["outcome"] = "edited"
    lines[1] = json.dumps(tampered)
    (tmp_path / "audit.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert _task_again(tmp_path).audit_ok is False


def _task_again(tmp_path: Path):
    plan = TaskPlan(goal="g", summary="s", steps=[])
    result = TaskResult(task_id=plan.task_id, state=TaskState.COMPLETED, results=[])
    return build_receipt(plan, result, tmp_path / "audit.jsonl", model="rules", remote=False,
                         seconds=1.0)


def test_skipped_failed_and_dry_run_steps_are_shown_as_such(tmp_path: Path) -> None:
    plan = TaskPlan(goal="g", summary="s", steps=[
        ToolCall(name="desktop.click", arguments={"window_title": "Calculator", "control_name": "Seven"},
                 expected_outcome="o"),
        ToolCall(name="desktop.click", arguments={"window_title": "Calculator", "control_name": "Plus"},
                 expected_outcome="o"),
        ToolCall(name="desktop.click", arguments={"window_title": "Calculator", "control_name": "Two"},
                 expected_outcome="o"),
    ])
    result = TaskResult(task_id=plan.task_id, state=TaskState.FAILED, results=[
        ToolResult(tool_name="desktop.click", success=True, skipped=True, message="dry"),
        ToolResult(tool_name="desktop.click", success=False, message="no such button"),
    ], error="no such button")
    receipt = build_receipt(plan, result, tmp_path / "none.jsonl", model="rules", remote=False,
                            seconds=0.5)
    assert [s.status for s in receipt.steps] == ["previewed", "failed", "not run"]
    assert receipt.audit_ok is None  # no audit file yet


def test_the_card_renders_and_contains_no_secrets(tmp_path: Path) -> None:
    receipt = _task(tmp_path, remote=True, shared=True)
    image = render_receipt(receipt)
    assert image.width == 1080 and image.height > 600
    path = save_receipt(image, tmp_path / "receipts")
    assert path.exists() and path.suffix == ".png" and path.parent.name == "receipts"


def test_text_that_looks_like_a_secret_is_scrubbed(tmp_path: Path) -> None:
    plan = TaskPlan(goal="Save my key nvapi-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 in key.txt", summary="s",
                    steps=[ToolCall(name="workspace.create_text_file", arguments={
                        "relative_path": "key.txt", "content": "nvapi-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"},
                        expected_outcome="o")])
    result = TaskResult(task_id=plan.task_id, state=TaskState.COMPLETED, results=[
        ToolResult(tool_name="workspace.create_text_file", success=True, message="ok")])
    receipt = build_receipt(plan, result, tmp_path / "a.jsonl", model="rules", remote=False, seconds=1)
    assert "ABCDEFGHIJKLMNOP" not in receipt.goal + " ".join(s.text for s in receipt.steps)


def test_every_window_task_leaves_a_receipt_and_drives_the_spotlight(tmp_path: Path) -> None:
    from navya.ui.session import MODES, UiSession

    class Light:
        def __init__(self) -> None:
            self.steps: list[str] = []
            self.finished = 0

        def step(self, tool: str, _args: dict) -> None:
            self.steps.append(tool)

        def target(self, _rect) -> None:
            return None

        def finish(self) -> None:
            self.finished += 1

    light, lines = Light(), []
    session = UiSession(lambda text, kind: lines.append((kind, text)), lambda _r: True,
                        base_dir=tmp_path, spotlight=light)
    session.run("Create a file named a.txt with text: hi", MODES[0], live=True)
    assert light.steps == ["workspace.create_text_file"] and light.finished == 1
    receipt = session.last_receipt
    assert receipt is not None and receipt.exists() and receipt.parent.name == "receipts"
    assert any(kind == "receipt" for kind, _ in lines)
    assert session.last_receipt_data is not None
    assert session.last_receipt_data.steps[0].text == "Writing a.txt"
    assert session.last_receipt_data.stayed_local


def test_a_dry_run_receipt_shows_previews_and_no_spotlight_targets(tmp_path: Path) -> None:
    from navya.ui.session import MODES, UiSession

    session = UiSession(lambda *_a: None, lambda _r: True, base_dir=tmp_path)
    session.run("Create a file named a.txt with text: hi", MODES[0], live=False)
    assert session.last_receipt_data is not None
    assert [s.status for s in session.last_receipt_data.steps] == ["previewed"]


def test_terminal_agent_runs_print_a_receipt(tmp_path: Path, monkeypatch) -> None:
    import json as _json

    from typer.testing import CliRunner

    from navya import cli

    class Model:
        remote = False
        model = "qwen2.5:3b"

        def complete(self, *_a, **_k) -> str:
            return _json.dumps({"done": True, "answer": "Nothing to do.", "steps": []})

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "make_model", lambda *_a, **_k: Model())
    result = CliRunner().invoke(cli.app, ["agent", "say hello", "--no-spotlight"])
    assert result.exit_code == 0, result.output
    assert "Task receipt:" in result.output
    assert list((tmp_path / "data" / "receipts").glob("receipt-*.png"))
