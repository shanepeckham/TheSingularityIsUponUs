"""Evidence-driven repository onboarding: profile, assess, and evolve a target checkout.

The evidence, specialist-output, and control-directive contracts are adapted from
Agentaeology (MIT License, Copyright (c) 2026 Reverse Engineering Swarm contributors).
Onboarding only reads the target checkout; its state lives in the controller directory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .pilot import PilotError

_CI_FILES = re.compile(
    r"(?:\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.ya?ml|azure-pipelines\.ya?ml"
    r"|\.circleci/config\.ya?ml|Jenkinsfile)\Z"
)
_RUN = re.compile(r"^(?P<indent>\s*)(?:-\s+)?run:\s*(?P<value>.*?)\s*$")
_BLOCK = re.compile(r"[|>][-+]?\d*\Z")
_VALIDATION = re.compile(
    r"\b(?:pytest|unittest|tox|nox|test|tests|validate\w*|lint|check|ruff|mypy|jest|vitest"
    r"|eslint|flake8|pylint)\b"
)
_INSTALL = re.compile(
    r"\b(?:pip|pipx|npm|pnpm|yarn|apt-get|apt|brew|gh extension|cargo|go)\s+(?:install|ci|add)\b"
    r"|^\s*uv\s+sync\b"
)
_MANIFESTS = (
    "pyproject.toml", "setup.py", "package.json", "Cargo.toml", "go.mod", "pom.xml",
    "build.gradle", "build.gradle.kts",
)  # fmt: skip
_IGNORED = {".git", ".release-flow", "node_modules", "vendor", "dist", "build", "target"}


@dataclass(frozen=True)
class CICommand:
    """A validation command declared by a CI workflow."""

    command: str
    source: str


@dataclass(frozen=True)
class Project:
    """A project root with its own manifest and test files."""

    path: str
    manifest: str
    test_files: int


@dataclass(frozen=True)
class Conflict:
    """File-name discovery disagrees with the CI-declared validation contract."""

    suggested: str
    suggested_source: str
    declared: str
    declared_source: str


@dataclass(frozen=True)
class RepositoryProfile:
    """What onboarding observed about a target checkout."""

    root: str
    files: tuple[str, ...]
    ci_files: tuple[str, ...]
    ci_commands: tuple[CICommand, ...]
    contract: str
    projects: tuple[Project, ...]
    conflicts: tuple[Conflict, ...]
    suggested_command: str
    suggested_source: str


def _is_validation(command: str) -> bool:
    return bool(_VALIDATION.search(command)) and not _INSTALL.search(command)


def parse_ci_commands(text: str, source: str) -> list[CICommand]:
    """Extract validation commands from CI `run:` steps without a YAML dependency."""
    lines = text.splitlines()
    commands: list[str] = []
    index = 0
    while index < len(lines):
        match = _RUN.match(lines[index])
        index += 1
        if not match:
            continue
        value = match.group("value")
        if value and not _BLOCK.fullmatch(value):
            commands.append(value.strip("'\""))
            continue
        indent = len(match.group("indent"))
        block: list[str] = []
        while index < len(lines) and (
            not lines[index].strip() or len(lines[index]) - len(lines[index].lstrip()) > indent
        ):
            block.append(lines[index].strip())
            index += 1
        if value.startswith(">"):
            commands.append(" ".join(line for line in block if line))
            continue
        pending = ""
        for line in block:
            if not line or line.startswith("#"):
                continue
            if line.endswith("\\"):
                pending += line[:-1].strip() + " "
                continue
            commands.append(pending + line)
            pending = ""
    return [CICommand(command, source) for command in commands if _is_validation(command)]


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return (
        (name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")))
        or bool(re.search(r"\.(?:test|spec)\.[cm]?[jt]sx?\Z", name))
        or name.endswith("_test.go")
        or bool(re.search(r"Tests?\.(?:java|kt|cs)\Z", name))
    )


def _projects(files: list[str]) -> tuple[Project, ...]:
    roots = {"."}
    manifest_for: dict[str, str] = {}
    for path in files:
        pure = PurePosixPath(path)
        if pure.name in _MANIFESTS or pure.suffix == ".csproj":
            parent = str(pure.parent)
            roots.add(parent)
            manifest_for.setdefault(parent, path)
    ordered = sorted(roots, key=lambda root: (root != ".", root))

    def owner(path: str) -> str:
        matches = [root for root in ordered if root != "." and path.startswith(f"{root}/")]
        return max(matches, key=len) if matches else "."

    counts = dict.fromkeys(ordered, 0)
    for path in files:
        if _is_test_file(path):
            counts[owner(path)] += 1
    return tuple(Project(root, manifest_for.get(root, ""), counts[root]) for root in ordered)


def _runner(command: str) -> str:
    return "pytest" if "pytest" in command else command.split(" -", 1)[0].strip()


def target_files(source: Path) -> list[str]:
    """List checkout files onboarding may read, excluding controller and vendored state."""
    from .spec_run import _checkout_files

    return [path for path in _checkout_files(source) if not _IGNORED.intersection(path.split("/"))]


def read_text(source: Path, path: str) -> str:
    from .spec_run import _read_small

    return _read_small(source, path)


def profile_repository(source: Path) -> RepositoryProfile:
    """Read the target checkout and describe its validation contract; never write to it."""
    from .spec_run import _detect_test_command

    source = Path(source).resolve()
    if not source.is_dir():
        raise PilotError(f"Target {source} is not a directory")
    files = sorted(target_files(source))
    ci_files = tuple(path for path in files if _CI_FILES.search(path))
    commands = tuple(
        command for path in ci_files for command in parse_ci_commands(read_text(source, path), path)
    )
    suggested, why = _detect_test_command(source, files)
    conflicts: tuple[Conflict, ...] = ()
    if commands and suggested and not any(_runner(suggested) in c.command for c in commands):
        first = commands[0]
        conflicts = (Conflict(suggested, why, first.command, first.source),)
    return RepositoryProfile(
        root=str(source),
        files=tuple(files),
        ci_files=ci_files,
        ci_commands=commands,
        contract="declared" if commands else "unknown",
        projects=_projects(files),
        conflicts=conflicts,
        suggested_command=suggested,
        suggested_source=why,
    )


def contract_evidence(profile: RepositoryProfile) -> tuple[str, ...]:
    """Summarize the validation contract for the owner who confirms commands."""
    if profile.contract == "unknown":
        lines = ["CI validation: unknown; no CI workflow declares a validation command"]
    else:
        lines = [f"CI validation: {c.command} ({c.source})" for c in profile.ci_commands]
    lines += [
        f"Conflict: discovery suggests {c.suggested!r} ({c.suggested_source}) but CI runs"
        f" {c.declared!r} ({c.declared_source})"
        for c in profile.conflicts
    ]
    lines += [
        f"Nested project: {p.path} ({p.manifest}, {p.test_files} test files)"
        for p in profile.projects
        if p.path != "."
    ]
    return tuple(lines)
