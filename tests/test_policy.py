from __future__ import annotations

import pytest

from navya.policy import PolicyEngine
from navya.schemas import RiskLevel


@pytest.mark.parametrize(
    ("risk", "allowed", "approval"),
    [
        (RiskLevel.READ_ONLY, True, False),
        (RiskLevel.LOCAL_WRITE, True, True),
        (RiskLevel.INTERACTIVE, True, True),
        (RiskLevel.EXTERNAL_SIDE_EFFECT, False, True),
        (RiskLevel.PROHIBITED, False, False),
    ],
)
def test_policy_is_independent_of_planner(
    risk: RiskLevel, allowed: bool, approval: bool
) -> None:
    decision = PolicyEngine().evaluate(risk)

    assert decision.allowed is allowed
    assert decision.requires_approval is approval
    assert decision.risk is risk
