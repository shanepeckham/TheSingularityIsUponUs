"""Load Disciplined AI Harness assets for Copilot SDK sessions."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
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
    name: str = "disciplined-ai-harness"
    description: str = ""
    dah: bool = True
    mcp_servers: dict[str, dict[str, object]] | None = field(default=None, compare=False)

    @property
    def agent_names(self) -> tuple[str, ...]:
        """Return the stable identifiers of the loaded agents."""
        return tuple(agent.name for agent in self.agents)

    def agent(self, name: str) -> HarnessAgent:
        """Return one agent by identifier or explain which agents exist."""
        for agent in self.agents:
            if agent.name == name:
                return agent
        raise HarnessPluginError(
            f"Plugin {self.name} has no agent {name!r}; choose one of: "
            + ", ".join(self.agent_names)
        )

    def session_options(self, agent: str | None = None) -> dict[str, object]:
        """Build session options; a selected agent's instructions lead the session.

        The SDK cannot pin a session to one custom agent, so the selected agent's prompt
        is appended to the system message and the others remain available as subagents.
        """
        content = self.rules
        if agent:
            selected = self.agent(agent)
            content = (
                f"{content}\n\n# Selected agent: {selected.name}\n\nAct as the "
                f"`{selected.name}` agent ({selected.description}) for this whole session.\n\n"
                f"{selected.prompt}"
            ).strip()
        options: dict[str, object] = {
            "custom_agents": [item.to_sdk_config() for item in self.agents],
        }
        if self.skill_names:
            options["skill_directories"] = [str(self.root / "skills")]
        if content:
            options["system_message"] = {"mode": "append", "content": content}
        servers = self.mcp_servers
        if servers is None and self.dah:
            servers = {
                "dah": {
                    "type": "local",
                    "command": sys.executable,
                    "args": ["-I", str(self.root / "dah" / "plugin_entry.py"), "mcp"],
                }
            }
        if servers:
            options["mcp_servers"] = servers
        return options


def installed_plugins_directory() -> Path:
    """Return where the Copilot CLI installs plugins."""
    home = os.environ.get("COPILOT_HOME")
    return (Path(home) if home else Path.home() / ".copilot") / "installed-plugins"


def discover_plugins(extra: Iterable[Path | str | None] = ()) -> list[HarnessPlugin]:
    """Load every installed Copilot plugin with agents, plus explicitly configured ones."""
    candidates = [path for path in extra if path]
    directory = installed_plugins_directory()
    if directory.is_dir():
        candidates.extend(marker.parent for marker in sorted(directory.glob("*/*/plugin.json")))
    plugins: dict[Path, HarnessPlugin] = {}
    for candidate in candidates:
        try:
            plugin = load_plugin(candidate)
        except HarnessPluginError:
            continue  # Plugins without usable agents cannot run a spec.
        plugins.setdefault(plugin.root, plugin)
    return list(plugins.values())


def load_plugin(plugin_path: Path | str) -> HarnessPlugin:
    """Load a DAH plugin with strict checks, or any other plugin that defines agents."""
    try:
        root = Path(plugin_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise HarnessPluginError(f"Plugin path cannot be resolved: {plugin_path}") from error
    marker = root / "plugin.json"
    try:
        metadata = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HarnessPluginError(f"Plugin marker is missing or invalid: {marker}") from error
    if not isinstance(metadata, dict):
        raise HarnessPluginError(f"Plugin marker is not a JSON object: {marker}")
    name = str(metadata.get("name") or root.name)
    description = str(metadata.get("description") or "")
    try:
        plugin = load_harness_plugin(root)
    except HarnessPluginError:
        pass
    else:
        return HarnessPlugin(
            plugin.root, plugin.agents, plugin.skill_names, plugin.rules, name, description
        )
    directory = next(
        (path for path in (root / "com.github.copilot/agents", root / "agents") if path.is_dir()),
        root / "agents",
    )
    skills = root / "skills"
    skill_names = (
        tuple(sorted(c.name for c in skills.iterdir() if (c / "SKILL.md").is_file()))
        if skills.is_dir()
        else ()
    )
    rules = "\n\n".join(
        _read_required_text(path)
        for path in sorted((root / "com.github.copilot/rules").glob("*.instructions.md"))
    )
    return HarnessPlugin(
        root,
        _load_agents(directory),
        skill_names,
        rules,
        name,
        description,
        dah=False,
        mcp_servers=_plugin_mcp_servers(root),
    )


def _plugin_mcp_servers(root: Path) -> dict[str, dict[str, object]]:
    """Adapt a plugin's local stdio MCP servers; remote servers are not started."""
    path = root / "mcp.json"
    if not path.is_file():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HarnessPluginError(f"Plugin MCP configuration is invalid: {path}") from error
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    adapted: dict[str, dict[str, object]] = {}
    for key, server in (servers or {}).items():
        if not isinstance(server, dict) or server.get("type", "stdio") not in {"stdio", "local"}:
            continue
        command, args = server.get("command"), server.get("args", [])
        if not isinstance(command, str) or not all(isinstance(a, str) for a in args):
            continue
        adapted[str(key)] = {
            "type": "local",
            "command": sys.executable if command == "python3" else command,
            "args": [arg.replace("${PLUGIN_ROOT}", str(root)) for arg in args],
        }
    return adapted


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


@dataclass(frozen=True)
class HarnessAdapter:
    """How one harness asks its agents to deliver and to specify work."""

    name: str

    def delivery_workflow(self, agent: str, slug: str) -> str:
        raise NotImplementedError

    def spec_method(self, spec_agent: str, slug: str) -> str:
        raise NotImplementedError


class DahAdapter(HarnessAdapter):
    """Disciplined AI Harness: RPI delivery and PRD-first specification."""

    def delivery_workflow(self, agent: str, slug: str) -> str:
        return f"""Use the Disciplined AI Harness RPI workflow in auto mode to deliver this specification:
research, plan, implement with tests, and review. Keep DAH artifacts in `specs/{slug}/`
(create it with `python3 -m dah new {slug}` if it does not exist) and cite `{slug}/T-###`
task IDs in `log.md`."""

    def spec_method(self, spec_agent: str, slug: str) -> str:
        return f"""Use the Disciplined AI Harness PRD workflow. Scaffold the folder with
`python3 -m dah new {slug} --with prd` if it does not exist, record the operator request
verbatim in `specs/{slug}/inputs.md`, then draft `specs/{slug}/prd.md` with functional
requirements, acceptance criteria and success measures. Run `python3 -m dah eval` and fix
findings. When the PRD is ready, set `specs/{slug}/state.json` to `phase: research`,
`next: RPI research` so implementation can start."""


class GenericAdapter(HarnessAdapter):
    """Any installed-plugin agent, instructed by role rather than by harness method."""

    def delivery_workflow(self, agent: str, slug: str) -> str:
        return f"""Act as the `{agent}` agent and deliver this specification end to end:
understand it, plan the work, implement it with tests, and check your result. Keep any notes
in `specs/{slug}/`."""

    def spec_method(self, spec_agent: str, slug: str) -> str:
        return f"""Act as the `{spec_agent}` agent. Write `specs/{slug}/prd.md`: the problem,
scope, functional requirements, and testable acceptance criteria for this request."""


DEFAULT_HARNESS = "dah"
HARNESS_ADAPTERS: dict[str, HarnessAdapter] = {
    "dah": DahAdapter("dah"),
    "generic": GenericAdapter("generic"),
}


def harness_adapter(name: str) -> HarnessAdapter:
    """Return the registered adapter or name the harnesses that exist."""
    try:
        return HARNESS_ADAPTERS[name]
    except KeyError:
        known = ", ".join(sorted(HARNESS_ADAPTERS))
        raise HarnessPluginError(f"unknown harness {name!r}; choose one of: {known}") from None
