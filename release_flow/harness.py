"""Load Disciplined AI Harness assets for Copilot SDK sessions."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

_REQUIRED_AGENTS = {"dah-prd-builder", "dah-rpi"}
_REQUIRED_SKILLS = {"dah-prd", "dah-rpi"}
_MCP_ARGS = ["-I", "${PLUGIN_ROOT}/dah/plugin_entry.py", "mcp"]


class HarnessPluginError(RuntimeError):
    """Raised when a configured Harness plugin cannot be loaded safely."""


@dataclass(frozen=True)
class HarnessAgent:
    """An agent definition adapted for the Copilot SDK."""

    name: str
    display_name: str
    description: str
    prompt: str

    def to_sdk_config(self) -> dict[str, object]:
        """Return the custom-agent configuration accepted by the SDK."""
        return {
            "name": self.name,
            "display_name": self.display_name,
            "description": self.description,
            "prompt": self.prompt,
            "infer": True,
        }


@dataclass(frozen=True)
class HarnessPlugin:
    """Validated Harness assets and their SDK session configuration."""

    root: Path
    agents: tuple[HarnessAgent, ...]
    skill_names: tuple[str, ...]
    rules: str

    @property
    def agent_names(self) -> tuple[str, ...]:
        """Return the stable identifiers of the loaded agents."""
        return tuple(agent.name for agent in self.agents)

    def session_options(self) -> dict[str, object]:
        """Build the additional session options for the Copilot SDK."""
        return {
            "custom_agents": [agent.to_sdk_config() for agent in self.agents],
            "skill_directories": [str(self.root / "skills")],
            "system_message": {"mode": "append", "content": self.rules},
            "mcp_servers": {
                "dah": {
                    "type": "local",
                    "command": sys.executable,
                    "args": ["-I", str(self.root / "dah" / "plugin_entry.py"), "mcp"],
                }
            },
        }


def load_harness_plugin(plugin_path: Path | str) -> HarnessPlugin:
    """Load and validate agent, skill, rules, and DAH MCP assets."""
    try:
        root = Path(plugin_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise HarnessPluginError(f"DAH plugin path cannot be resolved: {plugin_path}") from error

    if not root.is_dir():
        raise HarnessPluginError(f"DAH plugin path is not a directory: {root}")
    if not (root / "plugin.json").is_file():
        raise HarnessPluginError(f"DAH plugin marker is missing: {root / 'plugin.json'}")

    agents = _load_agents(root / "com.github.copilot" / "agents")
    missing_agents = _REQUIRED_AGENTS.difference(agent.name for agent in agents)
    if missing_agents:
        raise HarnessPluginError(
            f"DAH plugin is missing required agents: {', '.join(sorted(missing_agents))}"
        )

    skills_directory = root / "skills"
    if not skills_directory.is_dir():
        raise HarnessPluginError(f"DAH skills directory is missing: {skills_directory}")
    try:
        skill_names = tuple(
            sorted(
                child.name
                for child in skills_directory.iterdir()
                if child.is_dir() and (child / "SKILL.md").is_file()
            )
        )
    except OSError as error:
        raise HarnessPluginError(
            f"DAH skills directory cannot be read: {skills_directory}"
        ) from error
    missing_skills = _REQUIRED_SKILLS.difference(skill_names)
    if missing_skills:
        raise HarnessPluginError(
            f"DAH plugin is missing required skills: {', '.join(sorted(missing_skills))}"
        )

    rules_path = root / "com.github.copilot" / "rules" / "dah.instructions.md"
    rules = _read_required_text(rules_path)
    _validate_mcp_config(root)
    if not (root / "dah" / "plugin_entry.py").is_file():
        raise HarnessPluginError(
            f"DAH MCP entry point is missing: {root / 'dah' / 'plugin_entry.py'}"
        )

    return HarnessPlugin(
        root=root,
        agents=agents,
        skill_names=skill_names,
        rules=rules,
    )


def _load_agents(directory: Path) -> tuple[HarnessAgent, ...]:
    if not directory.is_dir():
        raise HarnessPluginError(f"DAH agents directory is missing: {directory}")

    agents: list[HarnessAgent] = []
    for path in sorted(directory.glob("*.agent.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise HarnessPluginError(f"DAH agent cannot be read: {path}") from error
        display_name, description, prompt = _parse_agent(path, text)
        agents.append(
            HarnessAgent(
                name=path.name.removesuffix(".agent.md"),
                display_name=display_name,
                description=description,
                prompt=prompt,
            )
        )

    names = [agent.name for agent in agents]
    if len(names) != len(set(names)):
        raise HarnessPluginError(f"DAH agent identifiers are duplicated in {directory}")
    if not agents:
        raise HarnessPluginError(f"DAH plugin contains no agent definitions: {directory}")
    return tuple(agents)


def _parse_agent(path: Path, text: str) -> tuple[str, str, str]:
    parts = text.split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        raise HarnessPluginError(f"DAH agent has invalid front matter: {path}")

    metadata: dict[str, str] = {}
    for line in parts[1].splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() in {"name", "description"}:
            metadata[key.strip()] = value.strip().strip("\"'")

    display_name = metadata.get("name", "")
    description = metadata.get("description", "")
    prompt = parts[2].strip()
    if not display_name or not description or not prompt:
        raise HarnessPluginError(
            f"DAH agent must define name, description, and prompt content: {path}"
        )
    return display_name, description, prompt


def _read_required_text(path: Path) -> str:
    try:
        content = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as error:
        raise HarnessPluginError(f"Required DAH asset cannot be read: {path}") from error
    if not content:
        raise HarnessPluginError(f"Required DAH asset is empty: {path}")
    return content


def _validate_mcp_config(root: Path) -> None:
    path = root / "mcp.json"
    try:
        config = json.loads(_read_required_text(path))
    except json.JSONDecodeError as error:
        raise HarnessPluginError(f"DAH MCP configuration is invalid JSON: {path}") from error

    servers = config.get("mcpServers") if isinstance(config, dict) else None
    server = servers.get("dah") if isinstance(servers, dict) else None
    if (
        not isinstance(server, dict)
        or server.get("type") != "stdio"
        or server.get("command") != "python3"
        or server.get("args") != _MCP_ARGS
    ):
        raise HarnessPluginError(
            f"DAH MCP configuration is unsupported; expected the bundled local server in {path}"
        )
