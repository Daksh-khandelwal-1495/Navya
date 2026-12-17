from __future__ import annotations

import json
import threading
import time

import pytest

from navya.planner import PlanningError
from navya.planners.tiered import TieredModel


class Fake:
    def __init__(self, name: str, delay: float = 0.0, fail: bool = False) -> None:
        self.name, self.delay, self.fail = name, delay, fail
        self.calls = 0
        self.release = threading.Event()

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.calls += 1
        if self.delay:
            self.release.wait(self.delay)
        if self.fail:
            raise PlanningError(f"{self.name} failed")
        return json.dumps({"by": self.name})


def request(observations: list | None = None, rejected: bool = False) -> str:
    body: dict = {"goal": "g", "observations": observations or []}
    if rejected:
        body["your_previous_reply_was_rejected"] = "bad"
    return json.dumps(body)


OK = {"step": 1, "tool": "t", "status": "ok", "result": "x"}
FAILED = {"step": 2, "tool": "t", "status": "failed", "result": "x"}
REMINDER = {"step": 2, "tool": "progress check", "status": "not done yet", "result": "x"}


@pytest.mark.parametrize(
    "user, expected",
    [
        (request(), "strong"),                      # first turn: plan
        (request([OK]), "fast"),                    # routine follow-up
        (request([OK, FAILED]), "strong"),          # recover from a failure
        (request([OK, REMINDER]), "strong"),        # something still missing
        (request([OK], rejected=True), "strong"),   # fix an unusable reply
    ],
)
def test_routes_turns_to_the_right_model(user: str, expected: str) -> None:
    model = TieredModel(Fake("strong"), Fake("fast"))
    assert json.loads(model.complete("s", user))["by"] == expected
    assert model.last_model == expected


def test_slow_answer_is_hedged_with_the_other_model() -> None:
    slow, fast = Fake("strong", delay=5.0), Fake("fast")
    model = TieredModel(slow, fast, hedge_after=0.1)
    started = time.monotonic()
    assert json.loads(model.complete("s", request()))["by"] == "fast"
    assert time.monotonic() - started < 2.0
    slow.release.set()


def test_failure_falls_back_to_the_other_model() -> None:
    model = TieredModel(Fake("strong", fail=True), Fake("fast"))
    assert json.loads(model.complete("s", request()))["by"] == "fast"


def test_both_failing_reports_an_error() -> None:
    model = TieredModel(Fake("strong", fail=True), Fake("fast", fail=True))
    with pytest.raises(PlanningError):
        model.complete("s", request())


def test_cli_builds_a_two_speed_nvidia_brain(monkeypatch) -> None:
    from navya import cli

    for name, value in {"NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_SHARE_RESULTS": "1",
                        "NAVYA_NVIDIA_API_KEY": "nvapi-x"}.items():
        monkeypatch.setenv(name, value)
    model = cli.make_model("nvidia", [])
    assert isinstance(model, TieredModel)
    assert model.fast.model == "nvidia/nemotron-3.5-lightning-30b-a3b"
    monkeypatch.setenv("NAVYA_TWO_SPEED", "0")
    assert not isinstance(cli.make_model("nvidia", []), TieredModel)


def test_hedge_only_mode_always_starts_with_the_strong_model() -> None:
    model = TieredModel(Fake("strong"), Fake("fast"), route=False)
    assert json.loads(model.complete("s", request([OK])))["by"] == "strong"


def test_cli_default_is_strong_first_with_hedging(monkeypatch) -> None:
    from navya import cli

    for name, value in {"NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_SHARE_RESULTS": "1",
                        "NAVYA_NVIDIA_API_KEY": "nvapi-x"}.items():
        monkeypatch.setenv(name, value)
    assert cli.make_model("nvidia", []).route is False
    monkeypatch.setenv("NAVYA_TWO_SPEED", "1")
    assert cli.make_model("nvidia", []).route is True
