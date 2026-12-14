"""Approval policy for external issue, pull-request, and merge actions."""

from typing import Literal

from .ledger import RunLedger

ApprovalMode = Literal["autonomous", "human"]
_ACTIONS = {"create_issue", "create_pull_request", "merge_pull_request"}


class ApprovalPolicy:
    """Authorize external actions and durably record each decision."""

    def __init__(self, mode: ApprovalMode, ledger: RunLedger) -> None:
        if mode not in {"autonomous", "human"}:
            raise ValueError("approval mode must be 'autonomous' or 'human'")
        self.mode = mode
        self.ledger = ledger

    def authorize(self, action: str) -> bool:
        """Return and persist whether the selected mode authorizes an action."""
        if action not in _ACTIONS:
            raise ValueError(f"unsupported approval action: {action}")

        if self.mode == "autonomous":
            approved = action != "merge_pull_request"
            actor = "autonomous-policy"
        else:
            response = input(f"Approve {action.replace('_', ' ')}? [y/N]: ")
            approved = response.strip().casefold() in {"y", "yes"}
            actor = "human"

        self.ledger.record_approval(action=action, approved=approved, actor=actor)
        return approved
