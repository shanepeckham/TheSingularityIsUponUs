"""Approval policy for external issue, pull-request, and merge actions."""

from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import Literal

from .config import DEFAULT_PROTECTED_PATHS
from .ledger import RunLedger

ApprovalMode = Literal["autonomous", "human"]
_ACTIONS = {"create_issue", "create_pull_request", "merge_pull_request"}


class ApprovalPolicy:
    """Authorize external actions and durably record each decision."""

    def __init__(
        self,
        mode: ApprovalMode,
        ledger: RunLedger,
        protected_paths: Sequence[str] = DEFAULT_PROTECTED_PATHS,
    ) -> None:
        if mode not in {"autonomous", "human"}:
            raise ValueError("approval mode must be 'autonomous' or 'human'")
        self.mode = mode
        self.ledger = ledger
        self.protected_paths = tuple(protected_paths)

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

    def authorize_protected_changes(self, changed_paths: Sequence[str]) -> bool:
        """Require and persist human approval when protected paths changed."""
        protected = sorted(
            {
                path
                for path in changed_paths
                if any(_matches_path_pattern(path, pattern) for pattern in self.protected_paths)
            }
        )
        if not protected:
            return True

        response = input(f"Approve protected path changes ({', '.join(protected)})? [y/N]: ")
        approved = response.strip().casefold() in {"y", "yes"}
        self.ledger.record_approval(
            action="protected_path_change",
            approved=approved,
            actor="human",
        )
        return approved


def _matches_path_pattern(path: str, pattern: str) -> bool:
    path_parts = PurePosixPath(path).parts
    pattern_parts = PurePosixPath(pattern).parts
    matched_positions = {0}

    for pattern_part in pattern_parts:
        if pattern_part == "**":
            matched_positions = {
                candidate
                for start in matched_positions
                for candidate in range(start, len(path_parts) + 1)
            }
        else:
            matched_positions = {
                position + 1
                for position in matched_positions
                if position < len(path_parts) and fnmatchcase(path_parts[position], pattern_part)
            }
        if not matched_positions:
            return False

    return len(path_parts) in matched_positions
