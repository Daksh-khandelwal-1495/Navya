"""Fail-closed authorization policy for registered tools."""

from __future__ import annotations

from dataclasses import dataclass

from navya.schemas import RiskLevel


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """The independent policy result for a requested tool."""

    allowed: bool
    risk: RiskLevel
    requires_approval: bool
    reason: str


class PolicyEngine:
    """Applies Navya's safety policy without trusting planner suggestions."""

    def evaluate(self, risk: RiskLevel) -> PolicyDecision:
        """Return a fail-closed decision for a registry-declared risk level."""

        if risk is RiskLevel.PROHIBITED:
            return PolicyDecision(
                False, risk, False, "This action is prohibited by Navya policy."
            )
        if risk is RiskLevel.EXTERNAL_SIDE_EFFECT:
            return PolicyDecision(
                False,
                risk,
                True,
                "External side effects are disabled in this milestone.",
            )
        if risk is RiskLevel.INTERACTIVE:
            return PolicyDecision(
                True,
                risk,
                True,
                "Interactive actions require an action-specific approval.",
            )
        if risk is RiskLevel.LOCAL_WRITE:
            return PolicyDecision(
                True, risk, True, "Local writes require an action-specific approval."
            )
        return PolicyDecision(True, risk, False, "Read-only action allowed.")
