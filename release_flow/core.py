"""
Core Release Flow implementation.

This module contains the main ReleaseFlow class that orchestrates
the automated release process using GitHub Copilot SDK.

⚠️  EXPERIMENTAL — This module uses unmanaged AI to autonomously modify
code, create branches, open pull requests, and optionally merge them.
AI-generated changes may introduce bugs, security vulnerabilities, or
unintended behaviour. Always review PRs before merging in production
repositories.
"""

import asyncio
import logging
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional, Dict, List, Any, Tuple

from .approval import ApprovalPolicy
from .backlog import Backlog
from .budget import BudgetLimitError, BudgetManager
from .harness import HarnessPlugin, HarnessPluginError, load_harness_plugin, session_permissions
from .ledger import RunLedger

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Lazy imports for optional dependencies
Github = None
GithubException = None
CopilotClient = None


def _ensure_github() -> None:
    """
    Ensure PyGithub is installed and imported.
    
    Raises:
        RuntimeError: If installation fails.
    """
    global Github, GithubException
    if Github is None:
        try:
            from github import Github as _Github, GithubException as _GithubException
            Github = _Github
            GithubException = _GithubException
        except ImportError:
            logger.info("Installing PyGithub...")
            try:
                subprocess.check_call(
                    [sys.executable, "-m", "pip", "install", "PyGithub"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE
                )
                from github import Github as _Github, GithubException as _GithubException
                Github = _Github
                GithubException = _GithubException
            except subprocess.CalledProcessError as e:
                raise RuntimeError(f"Failed to install PyGithub: {e.stderr.decode() if e.stderr else str(e)}") from e


def _ensure_copilot() -> None:
    """
    Ensure Copilot SDK is installed and imported.
    
    Raises:
        RuntimeError: If installation fails.
    """
    global CopilotClient
    if CopilotClient is None:
        try:
            from copilot.client import CopilotClient as _CopilotClient
            CopilotClient = _CopilotClient
        except ImportError:
            logger.info("Installing github-copilot-sdk...")
            try:
                subprocess.check_call(
                    [sys.executable, "-m", "pip", "install", "github-copilot-sdk"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE
                )
                from copilot.client import CopilotClient as _CopilotClient
                CopilotClient = _CopilotClient
            except subprocess.CalledProcessError as e:
                raise RuntimeError(f"Failed to install github-copilot-sdk: {e.stderr.decode() if e.stderr else str(e)}") from e


class ReleaseFlowError(Exception):
    """Custom exception for release flow errors."""
    pass


class ConfigurationError(ReleaseFlowError):
    """Exception raised for configuration errors."""
    pass


class GitOperationError(ReleaseFlowError):
    """Exception raised for git operation failures."""
    pass


class CopilotError(ReleaseFlowError):
    """Exception raised for Copilot SDK errors."""
    pass


class PROperationError(ReleaseFlowError):
    """Exception raised for pull request operation failures."""
    pass


@asynccontextmanager
async def copilot_session(flow_instance: 'ReleaseFlow'):
    """
    Context manager for Copilot SDK session.
    
    Ensures proper initialization and cleanup of Copilot client.
    
    Args:
        flow_instance: ReleaseFlow instance.
        
    Yields:
        The ReleaseFlow instance with initialized Copilot client.
    """
    try:
        await flow_instance.initialize_copilot()
        yield flow_instance
    finally:
        await flow_instance.close_copilot()


def _sanitize_branch_name(name: str) -> str:
    """
    Sanitize branch name to prevent injection attacks.
    
    Args:
        name: Raw branch name.
        
    Returns:
        Sanitized branch name safe for git operations.
    """
    # Remove any characters that could be used for command injection
    # Only allow alphanumeric, hyphens, underscores, and forward slashes
    sanitized = re.sub(r'[^a-zA-Z0-9\-_/]', '-', name)
    # Remove consecutive dashes and leading/trailing dashes
    sanitized = re.sub(r'-+', '-', sanitized).strip('-')
    # Prevent git ref manipulation
    sanitized = sanitized.replace('..', '-').replace('//', '/')
    return sanitized[:100]  # Limit length


def _sanitize_input(text: str, max_length: int = 1000) -> str:
    """
    Sanitize user input to prevent injection attacks.
    
    Args:
        text: Raw user input.
        max_length: Maximum allowed length.
        
    Returns:
        Sanitized text.
    """
    if not isinstance(text, str):
        raise ValueError("Input must be a string")
    
    # Limit length
    text = text[:max_length]
    
    # Remove null bytes and control characters except newlines and tabs
    text = ''.join(c for c in text if c == '\n' or c == '\t' or (ord(c) >= 32 and ord(c) != 127))
    
    return text


def _validate_repo_name(repo: str) -> bool:
    """
    Validate GitHub repository name format.
    
    Args:
        repo: Repository name in 'owner/name' format.
        
    Returns:
        True if valid, raises ValueError if invalid.
    """
    if not repo or not isinstance(repo, str):
        raise ValueError("Repository name must be a non-empty string")
    
    # Check format: owner/name
    pattern = r'^[a-zA-Z0-9][-a-zA-Z0-9]{0,38}/[a-zA-Z0-9_.-]{1,100}$'
    if not re.match(pattern, repo):
        raise ValueError(
            f"Invalid repository format: '{repo}'. "
            "Expected format: 'owner/name' (e.g., 'microsoft/vscode')"
        )
    
    return True


def _validate_path(path: Path, base_path: Path = None) -> Path:
    """
    Validate and resolve a file path to prevent path traversal attacks.
    
    Args:
        path: Path to validate.
        base_path: Optional base path to restrict access to.
        
    Returns:
        Resolved absolute path.
        
    Raises:
        ValueError: If path is invalid or attempts traversal.
    """
    try:
        resolved = path.resolve()
        
        if base_path:
            base_resolved = base_path.resolve()
            # Check if resolved path is within base path
            try:
                resolved.relative_to(base_resolved)
            except ValueError:
                raise ValueError(f"Path traversal detected: {path} is outside {base_path}")
        
        return resolved
    except (OSError, RuntimeError) as e:
        raise ValueError(f"Invalid path: {path}") from e


class ReleaseFlow:
    """
    Automated release flow using GitHub Copilot SDK.
    
    This class provides a complete CI/CD automation pipeline that:
    1. Evaluates a codebase using Copilot with a given prompt
    2. Implements recommended changes
    3. Creates a feature branch and commits changes
    4. Opens a pull request
    5. Waits for CI checks
    6. Merges the PR (optionally)
    7. Repeats with the next prompt
    
    Example:
        ```python
        from release_flow import ReleaseFlow, ReleaseFlowConfig
        
        config = ReleaseFlowConfig(
            repo="owner/repo",
            local_path=Path("."),
        )
        
        flow = ReleaseFlow(config)
        
        # Single iteration
        result = await flow.run_single_iteration(
            prompt="Add error handling",
            auto_merge=True
        )
        
        # Continuous mode
        results = await flow.run_continuous(auto_merge=True)
        ```
    """
    
    def __init__(self, config):
        """
        Initialize the release flow.
        
        Args:
            config: ReleaseFlowConfig instance with all settings.
            
        Raises:
            ConfigurationError: If configuration is invalid.
            ReleaseFlowError: If initialization fails.
        """
        try:
            from .config import ReleaseFlowConfig, DEFAULT_PROMPTS
        except ImportError:
            # Fallback for when module is run directly (not as package)
            from config import ReleaseFlowConfig, DEFAULT_PROMPTS
        
        if isinstance(config, dict):
            try:
                config = ReleaseFlowConfig(**config)
            except (TypeError, ValueError) as e:
                raise ConfigurationError(f"Invalid configuration: {e}") from e
        
        self.config = config
        
        # Validate and sanitize inputs
        try:
            _validate_repo_name(config.repo)
        except ValueError as e:
            raise ConfigurationError(str(e)) from e
            
        self.repo = config.repo
        
        # Validate local path
        try:
            self.local_path = _validate_path(Path(config.local_path))
            if not self.local_path.exists():
                raise ConfigurationError(f"Local path does not exist: {self.local_path}")
        except ValueError as e:
            raise ConfigurationError(f"Invalid local path: {e}") from e
        
        # Get GitHub token (never log or print the actual token)
        self.github_token = config.github_token or os.environ.get("GITHUB_TOKEN")
        if not self.github_token:
            self.github_token = self._get_gh_token()
        
        if not self.github_token:
            raise ConfigurationError(
                "GITHUB_TOKEN not set. Either set the environment variable, "
                "pass it in config, or run 'gh auth login'"
            )
        
        # Initialize GitHub client
        _ensure_github()
        try:
            self.github = Github(self.github_token, retry=None)
            self.gh_repo = self.github.get_repo(self.repo)
        except Exception as e:
            # Never expose the token in error messages
            raise ConfigurationError(f"Failed to connect to GitHub repository '{self.repo}': {type(e).__name__}") from e
        
        # Copilot client (initialized lazily)
        self.copilot_client = None
        self._harness_plugin: HarnessPlugin | None = None
        self._harness_load_attempted = False
        
        # Run tracking
        self.run_id = self.budget_run_id = uuid.uuid4().hex
        self.ledger = RunLedger(
            self.budget_run_id,
            directory=self.local_path / ".release-flow",
        )
        self.budget_manager = BudgetManager(config.budget, self.ledger)
        self.approval_policy = ApprovalPolicy(
            config.approval_mode,
            self.ledger,
            config.protected_paths,
        )
        
        # Use default prompts if none provided
        if not config.prompts:
            config.prompts = DEFAULT_PROMPTS.copy()
        
        # Initialise Operator (LLM-as-judge / product owner) if enabled
        self.operator = None
        if config.operator.enabled:
            from .judge import Operator
            self.operator = Operator(config, budget_manager=self.budget_manager)
            logger.info(
                f"Operator enabled (model: {config.operator.model or 'default'}, "
                f"agent model: {config.copilot.model or 'default'})"
            )

        # Keep generated run data out of subsequent release-flow changes.
        if config.operator.manage_gitignore:
            ignore_patterns = (
                config.operator.gitignore_patterns
                if config.operator.enabled
                else [".release-flow/"]
            )
            self._ensure_gitignore(ignore_patterns)
        
        logger.info(f"Initialized ReleaseFlow for repository: {self.repo}")
    
    def _ensure_gitignore(self, patterns: Optional[list[str]] = None) -> None:
        """Ignore run artifacts without editing repository policy during preparation."""
        gitignore_path = (
            self.local_path / self.run_git("rev-parse", "--git-path", "info/exclude").stdout.strip()
            if (self.local_path / ".git").exists()
            else self.local_path / ".gitignore"
        )
        patterns = patterns or self.config.operator.gitignore_patterns
        if not patterns:
            return

        # Read existing .gitignore content (if any)
        existing = ""
        if gitignore_path.is_file():
            existing = gitignore_path.read_text(encoding="utf-8")

        existing_lines = set(existing.splitlines())

        # Determine which patterns are missing
        missing = [p for p in patterns if p not in existing_lines]
        if not missing:
            return

        # Append missing patterns
        block = "\n# Release Flow artefacts (auto-managed)\n"
        block += "\n".join(missing) + "\n"

        gitignore_path.parent.mkdir(parents=True, exist_ok=True)
        with gitignore_path.open("a", encoding="utf-8") as f:
            # Ensure we start on a new line
            if existing and not existing.endswith("\n"):
                f.write("\n")
            f.write(block)

        logger.info("Added %d local Git ignore patterns to %s", len(missing), gitignore_path)

    def _get_gh_token(self) -> Optional[str]:
        """
        Try to get GitHub token from gh CLI.
        
        Returns:
            GitHub token if available, None otherwise.
        """
        try:
            result = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5
            )
            token = result.stdout.strip()
            if token:
                logger.info("GitHub token obtained from gh CLI")
                return token
            return None
        except subprocess.TimeoutExpired:
            logger.warning("Timeout while trying to get token from gh CLI")
            return None
        except (subprocess.CalledProcessError, FileNotFoundError):
            logger.debug("Could not obtain token from gh CLI")
            return None
    
    async def initialize_copilot(self) -> None:
        """
        Initialize the Copilot SDK client.
        
        Raises:
            CopilotError: If initialization fails.
        """
        try:
            _ensure_copilot()
            logger.info("Initializing Copilot SDK...")
            self.copilot_client = CopilotClient()
            await self.copilot_client.start()
            logger.info("Copilot SDK initialized successfully")
        except Exception as e:
            raise CopilotError(f"Failed to initialize Copilot SDK: {e}") from e
    
    async def close_copilot(self) -> None:
        """
        Close the Copilot SDK client.
        
        Ensures proper cleanup of resources.
        """
        if self.copilot_client:
            try:
                await self.copilot_client.stop()
                logger.info("Copilot SDK closed successfully")
            except Exception as e:
                logger.error(f"Error closing Copilot SDK: {e}")
            finally:
                self.copilot_client = None

    def _prepare_harness_plugin(self) -> HarnessPlugin | None:
        """Load configured Harness assets once before creating an SDK session."""
        if getattr(self, "_harness_load_attempted", False):
            return getattr(self, "_harness_plugin", None)
        self._harness_load_attempted = True
        plugin_path = getattr(self.config, "harness_plugin_path", None)
        if plugin_path is None:
            return None

        try:
            self._harness_plugin = load_harness_plugin(plugin_path)
        except HarnessPluginError as error:
            self.ledger.record_harness_load_failed(
                plugin_path=str(plugin_path),
                reason=str(error),
            )
            raise
        return self._harness_plugin
    
    def run_git(self, *args: str, check: bool = True, timeout: int = 30) -> subprocess.CompletedProcess:
        """
        Run a git command in the local repo.
        
        Args:
            *args: Git command arguments.
            check: Whether to raise on non-zero exit code.
            timeout: Command timeout in seconds.
            
        Returns:
            CompletedProcess instance.
            
        Raises:
            GitOperationError: If git command fails.
        """
        try:
            return subprocess.run(
                ["git", *args],
                cwd=self.local_path,
                capture_output=True,
                text=True,
                check=check,
                timeout=timeout
            )
        except subprocess.TimeoutExpired as e:
            raise GitOperationError(f"Git command timed out after {timeout}s: git {' '.join(args)}") from e
        except subprocess.CalledProcessError as e:
            raise GitOperationError(
                f"Git command failed: git {' '.join(args)}\n"
                f"Exit code: {e.returncode}\n"
                f"Error: {e.stderr}"
            ) from e
        except Exception as e:
            raise GitOperationError(f"Unexpected error running git command: {e}") from e
    
    def ensure_clean_state(self) -> None:
        """Prepare a supervised checkout without stashing or discarding user changes."""
        main_branch = self.config.git.main_branch
        if self.run_git("status", "--porcelain").stdout.strip():
            raise GitOperationError("Supervised checkout must be clean; use a separate checkout.")
        self.run_git("fetch", "origin", f"refs/heads/{main_branch}")
        self.run_git("checkout", main_branch)
        self.run_git("merge", "--ff-only", "FETCH_HEAD")
        if self.run_git("rev-parse", "HEAD").stdout != self.run_git("rev-parse", "FETCH_HEAD").stdout:
            raise GitOperationError("Supervised base has local commits; use a checkout of the remote base.")
    
    def create_branch(self, prompt: str) -> str:
        """
        Create a new branch for the changes.
        
        Args:
            prompt: The improvement prompt (used to generate branch name).
            
        Returns:
            The branch name.
        """
        # Sanitize inputs to prevent injection
        prefix = _sanitize_branch_name(self.config.git.branch_prefix)
        prompt_sanitized = _sanitize_input(prompt, max_length=200)
        
        words = prompt_sanitized.lower().split()[:4]
        branch_suffix = "-".join(w for w in words if w.isalnum())[:30]
        iteration = self.ledger.restore().iteration_count
        branch_name = _sanitize_branch_name(f"{prefix}/{self.run_id}-{iteration}-{branch_suffix}")
        
        print(f"🌿 Creating branch: {branch_name}")
        self.run_git("checkout", "-b", branch_name)
        
        return branch_name
    
    async def evaluate_and_implement(self, prompt: str) -> dict:
        """
        Use Copilot SDK to evaluate the codebase and implement changes.
        
        Args:
            prompt: The improvement prompt.
            
        Returns:
            Dict with files_changed, summary, and recommendations.
        """
        # Sanitize prompt to prevent injection
        prompt = _sanitize_input(prompt, max_length=2000)
        harness_plugin = self._prepare_harness_plugin()
        model_info = f" (model: {self.config.copilot.model})" if self.config.copilot.model else ""
        print(f"\n🤖 Evaluating codebase with Copilot{model_info}...")
        print(f"   Prompt: '{prompt[:100]}{'...' if len(prompt) > 100 else ''}'")
        
        full_prompt = f"""
You are analyzing and improving the codebase at {self.local_path}.

Task: {prompt}

Please:
1. First, analyze the codebase structure and identify areas for improvement
2. Provide specific recommendations with file paths and line numbers
3. Implement the recommended changes directly to the files
4. Ensure all changes maintain backward compatibility
5. Add or update tests if applicable
6. Update documentation if needed

After making changes, provide a summary of:
- Files modified
- Changes made
- Testing recommendations
- Any breaking changes (should be none)
"""
        if harness_plugin is not None:
            full_prompt += """

Follow the configured Disciplined AI Harness rules. For requirements-backed work,
use the DAH RPI workflow and resume its current phase; use DAH PRD Builder when a
PRD is needed. Keep one-sentence changes in the Harness quick lane.
"""
        
        session = None
        try:
            session_config: dict[str, object] = {
                "working_directory": str(self.local_path),
            }
            if self.config.copilot.model:
                session_config["model"] = self.config.copilot.model
            if harness_plugin is not None:
                session_config.update(harness_plugin.session_options())
            
            try:
                session = await self.copilot_client.create_session(
                    **session_config, **session_permissions()
                )
            except Exception as error:
                if harness_plugin is not None:
                    reason = (
                        "Copilot SDK session creation failed with "
                        f"{type(error).__name__}"
                    )
                    self.ledger.record_harness_load_failed(
                        plugin_path=str(harness_plugin.root),
                        reason=reason,
                    )
                    raise HarnessPluginError(reason) from error
                raise
            if harness_plugin is not None:
                self.ledger.record_harness_loaded(
                    plugin_path=str(harness_plugin.root),
                    agents=harness_plugin.agent_names,
                    skills=harness_plugin.skill_names,
                )
            
            response = await self.budget_manager.send_and_wait(
                session,
                full_prompt,
                timeout=self.config.copilot.timeout,
            )
            
            print("📝 Copilot response received")
            
            response_content = ""
            if response and hasattr(response, 'data'):
                if hasattr(response.data, 'content'):
                    response_content = response.data.content
                else:
                    response_content = str(response.data)
            elif response:
                response_content = str(response)
            
            result = self.run_git("status", "--porcelain")
            changed_files = [
                line.split()[-1] for line in result.stdout.strip().split("\n")
                if line.strip()
            ]
            
            return {
                "files_changed": changed_files,
                "summary": response_content,
                "recommendations": prompt,
            }
            
        except (BudgetLimitError, HarnessPluginError):
            raise
        except Exception as e:
            print(f"⚠️ Copilot evaluation failed: {e}")
            if harness_plugin is not None:
                raise
            if self.config.copilot.fallback_to_cli:
                return await self.budget_manager.run_unmeasured_call(
                    lambda: self._fallback_copilot_cli(prompt),
                    timeout=self.config.copilot.timeout,
                )
            raise
        finally:
            if session is not None:
                try:
                    await session.disconnect()
                except Exception as cleanup_error:
                    if sys.exc_info()[0] is None:
                        raise
                    logger.warning("Failed to destroy Copilot session: %s", cleanup_error)
    
    async def _fallback_copilot_cli(self, prompt: str) -> dict:
        """Fallback method using Copilot CLI directly."""
        print("🔄 Using Copilot CLI fallback...")
        
        # Sanitize all inputs
        prompt = _sanitize_input(prompt, max_length=2000)
        cli_command = _sanitize_input(self.config.copilot.cli_command, max_length=100)
        
        try:
            # Use list of arguments (not shell=True) to prevent injection
            result = subprocess.run(
                [cli_command, "--non-interactive", "-m", prompt],
                cwd=self.local_path,
                capture_output=True,
                text=True,
                timeout=self.config.copilot.timeout,
                shell=False,  # Explicitly disable shell
            )
            
            git_result = self.run_git("status", "--porcelain")
            changed_files = [
                line.split()[-1] for line in git_result.stdout.strip().split("\n")
                if line.strip()
            ]
            
            return {
                "files_changed": changed_files,
                "summary": result.stdout,
                "recommendations": prompt,
            }
            
        except subprocess.TimeoutExpired:
            raise ReleaseFlowError(f"Copilot CLI timed out after {self.config.copilot.timeout}s")
        except FileNotFoundError:
            raise ReleaseFlowError(
                f"Copilot CLI '{self.config.copilot.cli_command}' not found. "
                "Install from: https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli"
            )
    
    def commit_changes(self, prompt: str, files_changed: list) -> bool:
        """
        Commit the changes made by Copilot.
        
        Args:
            prompt: The improvement prompt.
            files_changed: List of changed files.
            
        Returns:
            True if changes were committed, False if no changes.
        """
        if not files_changed:
            print("ℹ️ No changes to commit")
            return False
        
        print(f"📦 Committing {len(files_changed)} changed files...")
        
        self.run_git("add", "-A")
        
        # Sanitize commit message components
        prefix = _sanitize_input(self.config.git.commit_prefix, max_length=50)
        prompt_sanitized = _sanitize_input(prompt, max_length=200)
        
        # Sanitize file names in the commit message
        safe_files = [_sanitize_input(f, max_length=200) for f in files_changed[:20]]
        
        commit_msg = f"""{prefix} {prompt_sanitized[:50]}{'...' if len(prompt_sanitized) > 50 else ''}

Automated improvement by Release Flow.

Files changed:
{chr(10).join(f'- {f}' for f in safe_files)}
{'... and more' if len(files_changed) > 20 else ''}

"""
        commit_msg = commit_msg.rstrip() + "\n\n"
        if self.config.task_ref:
            self.ledger.record_checkpoint("task_ref", self.config.task_ref)
            commit_msg += f"Refs: {self.config.task_ref}\n"
        commit_msg += f"Run-ID: {self.run_id}\n"
        
        self.run_git("commit", "-m", commit_msg)
        print("✅ Changes committed")
        return True
    
    def push_branch(self, branch_name: str):
        """Push the branch to origin."""
        print(f"⬆️ Pushing branch {branch_name}...")
        self.run_git("push", "-u", "origin", branch_name)
        print("✅ Branch pushed")

    def capture_candidate_diff(self) -> str:
        """Return the full candidate diff, including new untracked files."""
        untracked_output = self.run_git(
            "ls-files", "--others", "--exclude-standard", "-z"
        ).stdout
        if not isinstance(untracked_output, str):
            raise GitOperationError("Git did not return text while listing untracked files.")
        untracked_files = untracked_output.split("\0")
        untracked_files = [path for path in untracked_files if path]
        if untracked_files:
            self.run_git("add", "--intent-to-add", "--", *untracked_files)

        candidate_diff = self.run_git(
            "diff", "--no-ext-diff", "--binary", "HEAD"
        ).stdout
        if not isinstance(candidate_diff, str):
            raise GitOperationError("Git did not return text for the candidate diff.")
        return candidate_diff

    def get_candidate_changed_files(self) -> list[str]:
        """Return changed repository-relative paths, including rename sources."""
        output = self.run_git(
            "diff", "--name-only", "--no-renames", "-z", "HEAD"
        ).stdout
        if not isinstance(output, str):
            raise GitOperationError("Git did not return text for changed candidate paths.")
        return [path for path in output.split("\0") if path]

    def run_prepublication_tests(self) -> str:
        """Run the project test suite on the candidate and return its evidence."""
        command = [sys.executable, "-m", "pytest", "-v", "--tb=short"]
        result = subprocess.run(
            command,
            cwd=self.local_path,
            capture_output=True,
            text=True,
        )
        stdout = result.stdout
        stderr = result.stderr
        output_limit = 12000
        if len(stdout) > output_limit:
            stdout = "[Earlier output truncated]\n" + stdout[-output_limit:]
        if len(stderr) > output_limit:
            stderr = "[Earlier output truncated]\n" + stderr[-output_limit:]

        return (
            f"Command: {' '.join(command)}\n"
            f"Exit code: {result.returncode}\n"
            f"stdout:\n{stdout or '(empty)'}\n"
            f"stderr:\n{stderr or '(empty)'}"
        )

    def _release_confirmed_publication_rejection(
        self, action: str, reservation_id: str, error: Exception
    ) -> None:
        status = getattr(error, "status", None)
        if type(status) is int and 400 <= status < 500:
            self.ledger.release_publication_reservation(
                action=action,
                reservation_id=reservation_id,
                reason=f"GitHub rejected the request with HTTP {status}",
            )

    def create_issue(self, title: str, body: str) -> int:
        """Create an issue after reserving a durable per-run quota slot."""
        issue_title = _sanitize_input(title, max_length=256)
        issue_body = _sanitize_input(body, max_length=5000)
        if self.config.task_ref:
            self.ledger.record_checkpoint("task_ref", self.config.task_ref)
            issue_body += f"\n\nRefs: {self.config.task_ref}\nRun-ID: {self.run_id}"
        reservation_id = self.budget_manager.reserve_publication("issue")
        if not self.approval_policy.authorize("create_issue"):
            self.ledger.release_publication_reservation(
                action="issue",
                reservation_id=reservation_id,
                reason="Human approval was rejected",
            )
            raise ReleaseFlowError("Human approval was rejected; issue creation was skipped.")

        try:
            issue = self.gh_repo.create_issue(title=issue_title, body=issue_body)
        except GithubException as e:
            self._release_confirmed_publication_rejection("issue", reservation_id, e)
            raise ReleaseFlowError(f"Failed to create issue: {e}") from e

        self.ledger.record_publication_created(
            action="issue",
            reservation_id=reservation_id,
            identifier=str(issue.number),
        )
        print(f"✅ Issue created: #{issue.number}")
        return issue.number
    
    def create_pull_request(self, branch_name: str, prompt: str, summary: str) -> int:
        """
        Create a pull request on GitHub.
        
        Args:
            branch_name: The source branch.
            prompt: The improvement prompt.
            summary: Summary of changes.
            
        Returns:
            The PR number.
        """
        print("📋 Creating pull request...")
        
        # Sanitize all inputs for PR content
        prefix = _sanitize_input(self.config.pr.title_prefix, max_length=50)
        prompt_sanitized = _sanitize_input(prompt, max_length=500)
        summary_sanitized = _sanitize_input(summary, max_length=5000)
        branch_name_sanitized = _sanitize_branch_name(branch_name)
        
        pr_title = f"{prefix} {prompt_sanitized[:60]}{'...' if len(prompt_sanitized) > 60 else ''}"
        
        pr_body = f"""## Automated Improvement by Release Flow

### Prompt
> {prompt_sanitized}

### Summary
{summary_sanitized[:2000] if summary_sanitized else 'See commits for details.'}

### Review Checklist
- [ ] Changes are appropriate and safe
- [ ] Tests pass (if applicable)
- [ ] No breaking changes introduced
- [ ] Documentation updated (if needed)

---
*This PR was automatically generated by Release Flow.*
*Run ID: {self.run_id}*
"""
        if self.config.task_ref:
            self.ledger.record_checkpoint("task_ref", self.config.task_ref)
            pr_body += f"\nRefs: `{self.config.task_ref}`\n"

        reservation_id = self.budget_manager.reserve_publication("pull_request")
        if not self.approval_policy.authorize("create_pull_request"):
            self.ledger.release_publication_reservation(
                action="pull_request",
                reservation_id=reservation_id,
                reason="Human approval was rejected",
            )
            raise ReleaseFlowError("Human approval was rejected; PR creation was skipped.")
        try:
            pr = self.gh_repo.create_pull(
                title=pr_title,
                body=pr_body,
                head=branch_name_sanitized,
                base=self.config.git.main_branch,
            )
        except GithubException as e:
            self._release_confirmed_publication_rejection("pull_request", reservation_id, e)
            raise ReleaseFlowError(f"Failed to create PR: {e}") from e

        self.ledger.record_publication_created(
            action="pull_request",
            reservation_id=reservation_id,
            identifier=str(pr.number),
        )
        print(f"✅ Pull request created: #{pr.number}")
        print(f"   URL: {pr.html_url}")

        if self.config.on_pr_created:
            self.config.on_pr_created(pr.number, pr.html_url)

        return pr.number
    
    def request_review(self, pr_number: int):
        """Request a Copilot review on the PR."""
        if not self.config.pr.auto_request_review:
            return
        
        print(f"👀 Requesting review for PR #{pr_number}...")
        pr = self.gh_repo.get_pull(pr_number)
        pr.create_issue_comment(
            "🤖 @github-copilot please review this PR for:\n"
            "- Security issues\n"
            "- Code quality\n"
            "- Potential bugs\n"
            "- Test coverage\n"
        )
        print("✅ Review requested")
    
    def wait_for_checks(self, pr_number: int, *, expected_sha: str | None = None) -> bool:
        """
        Wait for CI checks to complete.
        
        Checks the current pull-request head using check runs and commit statuses.
        
        Args:
            pr_number: The PR number.
            
        Returns:
            True only when at least one CI source reports success and no source
            reports a pending, failed, missing, or unknown result.
        """
        print(f"⏳ Waiting for CI checks on PR #{pr_number}...")
        start_time = time.monotonic()
        timeout = self.config.pr.ci_timeout
        while True:
            if time.monotonic() - start_time >= timeout:
                print("⚠️ Timeout waiting for checks")
                return False

            pr = self.gh_repo.get_pull(pr_number)
            head_sha = getattr(getattr(pr, "head", None), "sha", None)
            if not isinstance(head_sha, str) or not head_sha:
                print("❌ Pull request has no verifiable head SHA")
                return False
            if expected_sha is not None and head_sha != expected_sha:
                print("❌ Pull request head is not the expected candidate")
                return False

            commit = self.gh_repo.get_commit(head_sha)
            check_runs = []
            check_run_state = None
            try:
                check_runs = list(commit.get_check_runs())
            except GithubException as e:
                if getattr(e, "status", None) == 403:
                    logger.debug("No permission to read check runs, falling back to status API")
                else:
                    logger.warning(f"Error checking check runs: {e}")
                    return False

            if check_runs:
                if any(run.status in ("queued", "in_progress") for run in check_runs):
                    check_run_state = "pending"
                elif all(
                    run.status == "completed" and run.conclusion == "success"
                    for run in check_runs
                ):
                    check_run_state = "success"
                else:
                    print("❌ Check runs failed or reported an unknown result")
                    return False

            try:
                combined_status = commit.get_combined_status()
            except GithubException as e:
                logger.warning(f"Error checking commit status: {e}")
                return False

            total_statuses = getattr(combined_status, "total_count", None)
            if type(total_statuses) is not int or total_statuses < 0:
                print("❌ Commit status returned an unknown result")
                return False

            status_state = None
            if total_statuses:
                state = getattr(combined_status, "state", None)
                if state in ("success", "pending"):
                    status_state = state
                else:
                    print(f"❌ Commit status reported an unknown or failed state: {state}")
                    return False

            if check_run_state == "pending" or status_state == "pending":
                if not self.config.pr.wait_for_ci:
                    print("⏸️ CI checks are still pending")
                    return False
                remaining = timeout - (time.monotonic() - start_time)
                if remaining <= 0:
                    print("⚠️ Timeout waiting for checks")
                    return False
                time.sleep(min(30, remaining))
                continue

            if check_run_state != "success" and status_state != "success":
                print("❌ No successful CI checks were reported")
                return False

            current_pr = self.gh_repo.get_pull(pr_number)
            current_head_sha = getattr(getattr(current_pr, "head", None), "sha", None)
            if current_head_sha != head_sha:
                if not self.config.pr.wait_for_ci:
                    print("❌ Pull request head changed while checking CI")
                    return False
                continue

            print("✅ CI checks passed for the current pull-request head")
            return True
    
    def merge_pull_request(self, pr_number: int, auto_merge: bool = False) -> bool:
        """
        Merge the pull request.
        
        Args:
            pr_number: The PR number.
            auto_merge: Whether to actually merge (vs just report).
            
        Returns:
            True if merged, False otherwise.
        """
        if not auto_merge:
            print(f"ℹ️ Auto-merge disabled. Please review PR #{pr_number} manually.")
            return False

        if self.approval_policy.mode == "autonomous":
            self.approval_policy.authorize("merge_pull_request")
            print("⛔ Autonomous approval mode never merges pull requests.")
            return False
        
        print(f"🔀 Merging PR #{pr_number}...")
        pr = self.gh_repo.get_pull(pr_number)
        head_sha = getattr(getattr(pr, "head", None), "sha", None)
        if not isinstance(head_sha, str) or not head_sha:
            print("❌ Cannot merge a pull request without a verifiable head SHA")
            return False

        if not self.wait_for_checks(pr_number, expected_sha=head_sha):
            print("❌ Pull request cannot be merged without passing CI checks")
            return False

        pr = self.gh_repo.get_pull(pr_number)
        current_head_sha = getattr(getattr(pr, "head", None), "sha", None)
        if current_head_sha != head_sha:
            print("❌ Pull request head changed after CI checks")
            return False

        if not self.approval_policy.authorize("merge_pull_request"):
            print("⛔ Human approval was rejected; pull request was not merged.")
            return False

        pr = self.gh_repo.get_pull(pr_number)
        approved_head_sha = getattr(getattr(pr, "head", None), "sha", None)
        if approved_head_sha != head_sha:
            print("❌ Pull request head changed while waiting for approval")
            return False
        
        try:
            merge_result = pr.merge(
                merge_method=self.config.pr.merge_method,
                commit_message=f"🤖 Merged Release Flow improvement (Run: {self.run_id})",
                sha=head_sha,
            )
            if getattr(merge_result, "merged", None) is not True:
                print("⚠️ GitHub did not confirm that the PR was merged")
                return False
            print("✅ PR merged successfully")
            
            if self.config.pr.delete_branch_after_merge:
                try:
                    ref = self.gh_repo.get_git_ref(f"heads/{pr.head.ref}")
                    ref.delete()
                    print(f"🗑️ Deleted branch {pr.head.ref}")
                except:
                    pass
            
            return True
        except GithubException as e:
            print(f"⚠️ Failed to merge: {e}")
            return False
    
    def run_build(self) -> bool:
        """Run the build/test process after merge."""
        print("🔨 Running build/test...")
        
        try:
            self.ensure_clean_state()
            
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-v", "--tb=short"],
                cwd=self.local_path,
                capture_output=True,
                text=True,
            )
            
            if result.returncode == 0:
                print("✅ Build/tests passed")
                return True
            else:
                print(f"⚠️ Tests failed:\n{result.stdout}\n{result.stderr}")
                return False
                
        except Exception as e:
            print(f"ℹ️ Build step skipped: {e}")
            return True
    
    async def run_single_iteration(
        self,
        prompt: str,
        auto_merge: bool = False,
    ) -> dict:
        """
        Run a single iteration of the release flow.
        
        Args:
            prompt: The improvement prompt.
            auto_merge: Whether to auto-merge after CI passes.
            
        Returns:
            Dict with results.
        """
        result = {
            "prompt": prompt,
            "run_id": self.run_id,
            "branch": None,
            "pr_number": None,
            "merged": False,
            "success": False,
            "error": None,
        }
        
        try:
            if self.config.approval_mode != "human":
                raise ReleaseFlowError("Unattended work must use the isolated internal docs pilot.")
            if not self.operator or not self.config.operator.judge_after_iteration:
                raise ReleaseFlowError("Operator judgement is required before publication.")
            self._harness_plugin = None
            self._harness_load_attempted = False
            self._prepare_harness_plugin()
            self.budget_manager.begin_iteration()
            self.ensure_clean_state()
            await self.initialize_copilot()
            
            branch_name = self.create_branch(prompt)
            result["branch"] = branch_name
            
            changes = await self.evaluate_and_implement(prompt)
            result["summary"] = changes["summary"]
            candidate_diff = self.capture_candidate_diff()
            candidate_files = self.get_candidate_changed_files()
            result["files_changed"] = candidate_files

            if not self.approval_policy.authorize_protected_changes(candidate_files):
                raise ReleaseFlowError(
                    "Human approval was rejected; protected changes were not published."
                )
            if not self.operator or not self.config.operator.judge_after_iteration:
                raise ReleaseFlowError("Operator judgement is required before publication.")
            if candidate_files:
                test_evidence = self.run_prepublication_tests()
                judgement = await self.operator.post_iteration_review(
                    {
                        "prompt": prompt,
                        "summary": changes["summary"],
                        "files_changed": candidate_files,
                        "candidate_diff": candidate_diff,
                        "test_evidence": test_evidence,
                    }
                )
                result["operator_verdict"] = judgement.get("verdict", "UNKNOWN")
                result["operator_evaluation"] = judgement.get("evaluation", "")
                result["operator_follow_up"] = judgement.get("follow_up", [])
                if self.config.operator.update_prompts_after_run:
                    backlog = Backlog(self.ledger.path.parent)
                    for follow_up in result["operator_follow_up"]:
                        backlog.enqueue(self.config.repo, follow_up)
                if result["operator_verdict"] != "PASS":
                    raise ReleaseFlowError(
                        "Operator judgement did not pass; publication is blocked."
                    )

            if self.capture_candidate_diff() != candidate_diff:
                raise ReleaseFlowError("Candidate changed during review; refusing publication.")
            if self.commit_changes(prompt, candidate_files):
                self.push_branch(branch_name)
                
                pr_number = self.create_pull_request(
                    branch_name, prompt, changes["summary"]
                )
                result["pr_number"] = pr_number
                
                self.request_review(pr_number)

                if auto_merge:
                    result["merged"] = self.merge_pull_request(pr_number, auto_merge=True)
                    if not result["merged"]:
                        raise ReleaseFlowError(
                            "CI or GitHub merge confirmation failed; iteration is not successful."
                        )
                    self.run_build()
                elif not self.wait_for_checks(pr_number):
                    raise ReleaseFlowError(
                        "CI checks failed, are missing, unknown, or timed out."
                    )
            
            result["success"] = True
            
        except Exception as e:
            result["error"] = str(e)
            if isinstance(e, BudgetLimitError):
                result["budget_stop_reason"] = e.limit_name
            elif isinstance(e, HarnessPluginError):
                result["fatal_stop_reason"] = "harness_plugin_load"
            print(f"❌ Error: {e}")
            
            if self.config.on_error:
                should_continue = self.config.on_error(e)
                if not should_continue:
                    raise
        
        finally:
            await self.close_copilot()
        
        return result
    
    async def run_continuous(
        self,
        prompts: list[str] | None = None,
        auto_merge: bool = False,
    ) -> list[dict]:
        """
        Run the release flow continuously.
        
        Args:
            prompts: List of prompts (uses config.prompts if not provided).
            auto_merge: Whether to auto-merge PRs.
            
        Returns:
            List of result dicts for each iteration.
        """
        prompts = prompts or self.config.prompts
        remaining_budget_iterations = self.budget_manager.remaining_iterations
        max_iterations = min(
            self.config.continuous.max_iterations,
            remaining_budget_iterations,
        )
        delay = self.config.continuous.delay_between_runs
        
        print("\n" + "=" * 60)
        print("🔄 STARTING CONTINUOUS RELEASE FLOW")
        print("=" * 60)
        print(f"Max iterations: {max_iterations}")
        print(f"Delay between runs: {delay}s")
        print(f"Auto-merge: {auto_merge}")
        print(f"Prompts: {len(prompts)}")
        print("=" * 60 + "\n")
        
        results: list[dict] = []
        if remaining_budget_iterations == 0:
            print("⛔ Budget limit max_iterations reached; no iterations remain.")
            return results
        if max_iterations == 0:
            return results
        if self.config.approval_mode != "human":
            result = await self.run_single_iteration(prompt="")
            self._print_summary([result])
            return [result]
        if not self.operator or not self.config.operator.judge_after_iteration:
            result = await self.run_single_iteration(prompt=prompts[0] if prompts else "")
            self._print_summary([result])
            return [result]

        self._harness_plugin = None
        self._harness_load_attempted = False
        try:
            self._prepare_harness_plugin()
        except HarnessPluginError as error:
            failure_result = {
                "prompt": prompts[0] if prompts else "",
                "run_id": self.run_id,
                "branch": None,
                "pr_number": None,
                "merged": False,
                "success": False,
                "error": str(error),
                "fatal_stop_reason": "harness_plugin_load",
            }
            if self.config.on_error and not self.config.on_error(error):
                raise
            results.append(failure_result)
            self._print_summary(results)
            return results
        
        # --- Operator pre-run: assess codebase and generate prompts ---
        # Skip when prompts are already loaded (e.g. from a prior --assess run).
        # This prevents overwriting operator-generated prompts.txt when the
        # agent is run with --with-operator after a separate --assess step.
        if (
            self.operator
            and self.config.operator.generate_prompts_before_run
            and not prompts
        ):
            try:
                print("\n" + "=" * 60)
                print("🔍 OPERATOR PRE-RUN ASSESSMENT")
                print("=" * 60 + "\n")
                operator_result = await self.operator.run_full_assessment(
                    update_prompts=True
                )
                # Use operator-generated prompts for this run
                if operator_result.get("prompts"):
                    prompts = operator_result["prompts"]
                    print(f"📋 Operator provided {len(prompts)} prioritised prompts")
            except BudgetLimitError:
                raise
            except Exception as e:
                logger.warning(f"Operator pre-run assessment failed: {e}")
                print(f"⚠️  Operator assessment failed, using existing prompts: {e}")
        elif self.operator and prompts:
            print(f"📋 Using {len(prompts)} existing prompts (skipping operator re-assessment)")
        
        backlog = Backlog(self.budget_manager.ledger.path.parent)
        for prompt in prompts:
            backlog.enqueue(self.config.repo, prompt)
        queued = backlog.list(self.config.repo, "prompt", state="queued")[:max_iterations]
        for iteration, item in enumerate(queued):
            if not backlog.transition(
                item.run_id, previous="queued", state="running", execution_id=self.run_id,
            ):
                continue
            prompt = item.text
            
            print(f"\n{'=' * 60}")
            print(f"📍 ITERATION {iteration + 1}/{max_iterations}")
            print(f"{'=' * 60}\n")
            
            if self.config.on_iteration_start:
                self.config.on_iteration_start(iteration, prompt)
            
            result = await self.run_single_iteration(
                prompt=prompt,
                auto_merge=auto_merge,
            )
            backlog.transition(
                item.run_id, previous="running", state="done" if result["success"] else "failed",
            )
            if (
                not result.get("budget_stop_reason")
                and self.budget_manager.remaining_iterations == 0
            ):
                result["budget_stop_reason"] = "max_iterations"
            results.append(result)
            
            if self.config.on_iteration_end:
                self.config.on_iteration_end(iteration, result)
            
            if result.get("fatal_stop_reason"):
                print(f"⛔ Stopping due to {result['fatal_stop_reason']}")
                break

            if result.get("budget_stop_reason"):
                print(f"⛔ Stopping at budget limit {result['budget_stop_reason']}")
                break

            if not result["success"] and self.config.continuous.stop_on_failure:
                print("⛔ Stopping due to failure")
                break
            
            if iteration < len(queued) - 1:
                print(f"\n⏰ Waiting {delay}s before next iteration...")
                await asyncio.sleep(delay)
        
        self._print_summary(results)
        
        return results
    
    def _print_summary(self, results: list[dict]):
        """Print a summary of all iterations."""
        print("\n" + "=" * 60)
        print("📊 RELEASE FLOW SUMMARY")
        print("=" * 60)
        
        for i, r in enumerate(results, 1):
            status = "✅" if r["success"] else "❌"
            merged = "🔀" if r["merged"] else "⏸️"
            print(f"{status} Iteration {i}: {r['prompt'][:40]}... "
                  f"PR: #{r['pr_number'] or 'N/A'} {merged}")
