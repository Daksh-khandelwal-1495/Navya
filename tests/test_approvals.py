from __future__ import annotations

from uuid import uuid4

from navya.approvals import ApprovalManager


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make() -> tuple[ApprovalManager, FakeClock]:
    clock = FakeClock()
    return ApprovalManager(ttl_seconds=60, clock=clock), clock


def test_request_describes_exact_action() -> None:
    manager, _ = make()
    task_id = uuid4()
    request = manager.request(task_id, "workspace.create_text_file", {"b": 1, "a": 2}, "Creates a file")

    assert request.task_id == task_id
    assert request.tool_name == "workspace.create_text_file"
    assert request.target == '{"a":2,"b":1}'
    assert request.consequence == "Creates a file"
    assert request.nonce


def test_ungranted_request_cannot_be_consumed() -> None:
    manager, _ = make()
    task_id = uuid4()
    manager.request(task_id, "t", {"x": 1}, "c")

    assert manager.consume(task_id, "t", {"x": 1}) is False


def test_granted_approval_is_one_time() -> None:
    manager, _ = make()
    task_id = uuid4()
    request = manager.request(task_id, "t", {"x": 1}, "c")
    manager.grant(request.nonce)

    assert manager.consume(task_id, "t", {"x": 1}) is True
    assert manager.consume(task_id, "t", {"x": 1}) is False


def test_approval_does_not_cover_changed_target_tool_or_task() -> None:
    manager, _ = make()
    task_id = uuid4()
    request = manager.request(task_id, "t", {"x": 1}, "c")
    manager.grant(request.nonce)

    assert manager.consume(task_id, "t", {"x": 2}) is False
    assert manager.consume(task_id, "other", {"x": 1}) is False
    assert manager.consume(uuid4(), "t", {"x": 1}) is False
    assert manager.consume(task_id, "t", {"x": 1}) is True


def test_approval_expires() -> None:
    manager, clock = make()
    task_id = uuid4()
    request = manager.request(task_id, "t", {}, "c")
    manager.grant(request.nonce)
    clock.now += 61

    assert manager.consume(task_id, "t", {}) is False


def test_grant_unknown_or_expired_nonce_is_rejected() -> None:
    manager, clock = make()
    assert manager.grant("nope") is False
    request = manager.request(uuid4(), "t", {}, "c")
    clock.now += 61
    assert manager.grant(request.nonce) is False
