"""
Configuration classes for the Release Flow framework.

This module provides dataclasses for configuring the release flow,
making it easy to customize for different projects.
"""

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal, Optional, Callable

from .backlog import validate_task_ref

DEFAULT_PROTECTED_PATHS = (
    "release_flow/**",
    "operator_prompts/**",
    ".github/**",
    "tests/**",
    "test_security.py",
    "dah.json",
    "specs/**",
    "pyproject.toml",
    "uv.lock",
)


@dataclass
class GitConfig:
    """Configuration for Git operations."""
    
    main_branch: str = "main"
    """The main/default branch name (e.g., 'main' or 'master')."""
    
    branch_prefix: str = "copilot-improvement"
    """Prefix for feature branches created by the release flow."""
    
    commit_prefix: str = "🤖 Copilot:"
    """Prefix for commit messages."""
    
    auto_stash: bool = True
    """Deprecated compatibility field; supervised work now refuses a dirty checkout."""
    
    force_reset: bool = True
    """Deprecated compatibility field; the controller no longer resets the checkout."""


@dataclass
class CopilotConfig:
    """Configuration for Copilot SDK integration."""
    
    timeout: int = 300
    """Timeout in seconds for Copilot operations."""
    
    model: Optional[str] = None
    """Model to use (e.g., 'gpt-4o', 'claude-3.5-sonnet'). None uses default."""
    
    fallback_to_cli: bool = True
    """Whether to fall back to Copilot CLI if SDK fails."""
    
    cli_command: str = "copilot"
    """The command to invoke Copilot CLI."""


@dataclass
class PRConfig:
    """Configuration for Pull Request creation and management."""
    
    title_prefix: str = "🤖 Copilot:"
    """Prefix for PR titles."""
    
    auto_request_review: bool = True
    """Whether to automatically request a Copilot review."""
    
    merge_method: str = "squash"
    """Merge method: 'merge', 'squash', or 'rebase'."""
    
    wait_for_ci: bool = True
    """Whether to wait for CI checks before merging."""
    
    ci_timeout: int = 600
    """Timeout in seconds for waiting for CI checks."""
    
    delete_branch_after_merge: bool = True
    """Whether to delete the branch after merging."""


@dataclass
class ContinuousConfig:
    """Configuration for continuous release flow mode."""
    
    max_iterations: int = 10
    """Maximum number of iterations to run."""
    
    delay_between_runs: int = 3600
    """Delay in seconds between iterations (default: 1 hour)."""
    
    stop_on_failure: bool = False
    """Whether to stop the flow if an iteration fails."""


MAX_FILE_MIB = 10
"""Highest per-run file size limit an operator may set (DEC-005)."""


@dataclass
class BudgetConfig:
    """Configurable spend, execution, and publication limits for one run."""

    max_premium_requests: int = 100
    max_agent_calls: int = 60
    max_runtime_minutes: int = 120
    max_iterations: int = 5
    max_issues: int = 5
    max_pull_requests: int = 3
    max_file_mib: int = 1

    def __post_init__(self) -> None:
        for name in (
            "max_premium_requests",
            "max_agent_calls",
            "max_runtime_minutes",
            "max_iterations",
            "max_issues",
            "max_pull_requests",
            "max_file_mib",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if not 1 <= self.max_file_mib <= MAX_FILE_MIB:
            raise ValueError(f"File size limit must be from 1 to {MAX_FILE_MIB} MiB")


@dataclass
class OperatorConfig:
    """Configuration for the Operator (LLM-as-judge / product owner).

    The Operator uses a *different* model from the self-improving agent to
    provide independent assessment, roadmap definition, and change evaluation.
    """

    enabled: bool = False
    """Whether the Operator is active. When False the agent runs unsupervised."""

    model: Optional[str] = "claude-3.5-sonnet"
    """Model for the Operator. MUST differ from CopilotConfig.model."""

    timeout: int = 300
    """Timeout in seconds for Operator LLM calls."""

    judge_after_iteration: bool = True
    """When True, the Operator reviews each candidate before publication."""

    generate_prompts_before_run: bool = True
    """When True, the Operator runs a full assessment and writes prompts.txt
    before the continuous run begins."""

    update_prompts_after_run: bool = True
    """When True, the Operator refreshes prompts.txt after all iterations
    complete, incorporating follow-up items from judging."""

    prompts_file: str = "prompts.txt"
    """Path to the prompts file the Operator manages."""

    operator_prompts_dir: Optional[str] = None
    """Directory containing Operator prompt template files (assess.md,
    roadmap.md, generate_prompts.md, judge.md). When None, built-in
    defaults are used."""

    constitution_file: Optional[str] = None
    """Path to a constitution file containing first principles that the
    Operator must always adhere to. The contents are prepended to every
    prompt the Operator sends. When None, no constitution is applied."""

    stop_on_fail_verdict: bool = False
    """When True, stop the continuous run if the Operator gives a FAIL verdict."""

    manage_gitignore: bool = True
    """When True, automatically add release flow artefacts (prompts.txt,
    operator_prompts/, etc.) to the target repo's .gitignore so that git
    stash/reset/pull operations do not overwrite them."""

    gitignore_patterns: list[str] = None  # type: ignore[assignment]
    """Glob patterns to add to .gitignore. Defaults to common release flow
    artefacts when None."""

    def __post_init__(self):
        if self.gitignore_patterns is None:
            self.gitignore_patterns = [
                "prompts.txt",
                "operator_prompts/",
                "validation_report.txt",
                ".release-flow/",
            ]


@dataclass
class ReleaseFlowConfig:
    """Main configuration for the Release Flow framework.

    ⚠️  EXPERIMENTAL — This framework uses unmanaged AI to autonomously
    modify code, create PRs, and optionally merge them. AI-generated
    changes may introduce bugs or security vulnerabilities. Always
    review PRs before merging in production repositories.
    """
    """
    Main configuration for the Release Flow framework.
    
    This dataclass combines all sub-configurations and provides
    sensible defaults for most use cases.
    
    Example:
        ```python
        from release_flow import ReleaseFlowConfig, ReleaseFlow
        
        config = ReleaseFlowConfig(
            repo="owner/repo",
            local_path=Path("."),
            prompts=["Fix security issues", "Add tests"],
        )
        
        flow = ReleaseFlow(config)
        ```
    """
    
    # Required settings
    repo: str = ""
    """Repository in 'owner/name' format (e.g., 'microsoft/vscode')."""
    
    local_path: Path = field(default_factory=Path.cwd)
    """Local path to the repository."""
    
    # Authentication
    github_token: Optional[str] = None
    """GitHub personal access token. Falls back to gh CLI if not set."""
    
    # Prompts for improvements
    prompts: list[str] = field(default_factory=list)
    """List of prompts during continuous mode."""
    
    # Sub-configurations
    git: GitConfig = field(default_factory=GitConfig)
    """Git-related configuration."""
    
    copilot: CopilotConfig = field(default_factory=CopilotConfig)
    """Copilot SDK configuration."""

    harness_plugin_path: Optional[Path] = None
    """Optional path to the Disciplined AI Harness plugin root."""
    
    pr: PRConfig = field(default_factory=PRConfig)
    """Pull request configuration."""
    
    continuous: ContinuousConfig = field(default_factory=ContinuousConfig)
    """Continuous mode configuration."""
    
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    """Per-run spend, execution, and publication limits."""

    approval_mode: Literal["autonomous", "human"] = "human"
    """Approval policy for issue, pull-request, and merge actions."""

    task_ref: str | None = None
    """Optional DAH task reference for a supervised single iteration."""

    protected_paths: list[str] = field(default_factory=list)
    """Additional repository-relative glob patterns requiring human approval."""

    operator: OperatorConfig = field(default_factory=OperatorConfig)
    """Operator (LLM-as-judge / product owner) configuration."""
    
    # Callbacks (for custom integrations)
    on_iteration_start: Optional[Callable[[int, str], None]] = None
    """Callback called at the start of each iteration: (iteration, prompt)."""
    
    on_iteration_end: Optional[Callable[[int, dict], None]] = None
    """Callback called at the end of each iteration: (iteration, result)."""
    
    on_pr_created: Optional[Callable[[int, str], None]] = None
    """Callback when a PR is created: (pr_number, url)."""
    
    on_error: Optional[Callable[[Exception], bool]] = None
    """Callback on error. Return True to continue, False to stop."""
    
    def __post_init__(self):
        """Validate configuration after initialization."""
        if isinstance(self.local_path, str):
            self.local_path = Path(self.local_path)
        if isinstance(self.harness_plugin_path, str):
            self.harness_plugin_path = Path(self.harness_plugin_path)
        elif self.harness_plugin_path is not None and not isinstance(
            self.harness_plugin_path, Path
        ):
            raise ValueError("harness_plugin_path must be a filesystem path or None")

        if self.approval_mode not in {"autonomous", "human"}:
            raise ValueError("approval_mode must be 'autonomous' or 'human'")
        if self.task_ref is not None:
            validate_task_ref(self.task_ref)
        
        if not isinstance(self.protected_paths, list):
            raise ValueError("protected_paths must be a list of relative glob patterns")
        for pattern in self.protected_paths:
            if (
                not isinstance(pattern, str)
                or not pattern
                or pattern != pattern.strip()
                or "\\" in pattern
                or any(part in {"", ".", ".."} for part in pattern.split("/"))
                or PurePosixPath(pattern).is_absolute()
            ):
                raise ValueError(
                    "protected_paths entries must be non-empty repository-relative POSIX "
                    "glob patterns without '.' or '..' segments"
                )
        self.protected_paths = list(
            dict.fromkeys((*DEFAULT_PROTECTED_PATHS, *self.protected_paths))
        )

        # Validate repository format
        if self.repo:
            import re
            pattern = r'^[a-zA-Z0-9][-a-zA-Z0-9]{0,38}/[a-zA-Z0-9_.-]{1,100}$'
            if not re.match(pattern, self.repo):
                raise ValueError(
                    f"Invalid repository format: '{self.repo}'. "
                    "Expected format: 'owner/name' (e.g., 'microsoft/vscode')"
                )
        
        # Validate timeout values are positive
        if hasattr(self.copilot, 'timeout') and self.copilot.timeout <= 0:
            raise ValueError("Copilot timeout must be positive")
        
        if hasattr(self.pr, 'ci_timeout') and self.pr.ci_timeout <= 0:
            raise ValueError("CI timeout must be positive")
        
        # Validate continuous config
        if hasattr(self.continuous, 'max_iterations') and self.continuous.max_iterations <= 0:
            raise ValueError("Max iterations must be positive")
        
        if hasattr(self.continuous, 'delay_between_runs') and self.continuous.delay_between_runs < 0:
            raise ValueError("Delay between runs cannot be negative")
        
        # Validate operator config
        if hasattr(self.operator, 'timeout') and self.operator.timeout <= 0:
            raise ValueError("Operator timeout must be positive")
        
        # Keep the Operator independent from the agent it evaluates.
        if self.operator.enabled and self.copilot.model and self.operator.model:
            if self.copilot.model == self.operator.model:
                raise ValueError(
                    f"Operator model must differ from agent model "
                    f"('{self.copilot.model}')"
                )


# Default prompts for code improvement
DEFAULT_PROMPTS = [
    "Review this codebase for security vulnerabilities and implement fixes",
    "Identify code quality issues and refactor for better maintainability",
    "Add comprehensive error handling where missing",
    "Add or improve unit tests for untested functions",
    "Optimize performance bottlenecks",
    "Update documentation and add missing docstrings",
    "Check for and update deprecated dependencies",
]
