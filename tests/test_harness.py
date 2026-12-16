import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from release_flow.core import ReleaseFlow
from release_flow.harness import HarnessPluginError, load_harness_plugin
from release_flow.ledger import RunLedger


def create_harness_plugin(root):
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"disciplined-ai-harness"}\n', encoding="utf-8")
    agents_dir = root / "com.github.copilot" / "agents"
    agents_dir.mkdir(parents=True)
    for agent_id, display_name in (
        ("dah-prd-builder", "DAH PRD Builder"),
        ("dah-rpi", "DAH RPI"),
    ):
        (agents_dir / f"{agent_id}.agent.md").write_text(
            f"---\nname: {display_name}\ndescription: Agent for {display_name}.\n---\n"
            "Follow the corresponding DAH skill.",
            encoding="utf-8",
        )

    skills_dir = root / "skills"
    for skill_name in ("dah-prd", "dah-rpi"):
        skill_dir = skills_dir / skill_name
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(f"# {skill_name}\n", encoding="utf-8")

    rules_dir = root / "com.github.copilot" / "rules"
    rules_dir.mkdir()
    (rules_dir / "dah.instructions.md").write_text("# DAH rules\n", encoding="utf-8")
    mcp = {
        "mcpServers": {
            "dah": {
                "type": "stdio",
                "command": "python3",
                "args": ["-I", "${PLUGIN_ROOT}/dah/plugin_entry.py", "mcp"],
            }
        }
    }
    (root / "mcp.json").write_text(json.dumps(mcp), encoding="utf-8")
    entry_point = root / "dah" / "plugin_entry.py"
    entry_point.parent.mkdir()
    entry_point.write_text("", encoding="utf-8")
    return root


def test_given_valid_plugin_when_loaded_then_sdk_options_include_prd_rpi_and_dah_tools(
    tmp_path,
):
    plugin_root = create_harness_plugin(tmp_path / "plugin")

    plugin = load_harness_plugin(plugin_root)
    options = plugin.session_options()

    assert set(plugin.agent_names) == {"dah-prd-builder", "dah-rpi"}
    assert plugin.skill_names == ("dah-prd", "dah-rpi")
    assert options["skill_directories"] == [str(plugin_root / "skills")]
    assert options["system_message"] == {"mode": "append", "content": "# DAH rules"}
    assert options["mcp_servers"]["dah"]["command"] == sys.executable
    assert options["mcp_servers"]["dah"]["args"] == [
        "-I",
        str(plugin_root / "dah" / "plugin_entry.py"),
        "mcp",
    ]


def test_given_missing_required_skill_when_loaded_then_plugin_fails_closed(tmp_path):
    plugin_root = create_harness_plugin(tmp_path / "plugin")
    (plugin_root / "skills" / "dah-rpi" / "SKILL.md").unlink()

    with pytest.raises(HarnessPluginError, match="missing required skills: dah-rpi"):
        load_harness_plugin(plugin_root)


@pytest.mark.asyncio
async def test_given_configured_plugin_when_session_opens_then_assets_are_passed_and_recorded(
    tmp_path,
):
    plugin_root = create_harness_plugin(tmp_path / "plugin")
    session = SimpleNamespace(destroy=AsyncMock())
    flow = object.__new__(ReleaseFlow)
    flow.config = SimpleNamespace(
        copilot=SimpleNamespace(model="test-model", timeout=30, fallback_to_cli=True),
        harness_plugin_path=plugin_root,
    )
    flow.local_path = tmp_path
    flow.ledger = RunLedger("harness-session", directory=tmp_path)
    flow.copilot_client = SimpleNamespace(create_session=AsyncMock(return_value=session))
    flow.budget_manager = SimpleNamespace(
        send_and_wait=AsyncMock(
            return_value=SimpleNamespace(data=SimpleNamespace(content="implemented"))
        )
    )
    flow.run_git = Mock(return_value=SimpleNamespace(stdout=""))
    flow._harness_plugin = None
    flow._harness_load_attempted = False

    result = await flow.evaluate_and_implement("improve the project")

    session_config = flow.copilot_client.create_session.await_args.args[0]
    assert set(agent["name"] for agent in session_config["custom_agents"]) == {
        "dah-prd-builder",
        "dah-rpi",
    }
    assert session_config["skill_directories"] == [str(plugin_root / "skills")]
    assert result["summary"] == "implemented"
    record = flow.ledger.restore().harness_loads[0]
    assert record.plugin_path == str(plugin_root)
    assert set(record.agents) == {"dah-prd-builder", "dah-rpi"}
    assert record.skills == ("dah-prd", "dah-rpi")


@pytest.mark.asyncio
async def test_given_sdk_rejects_harness_session_when_evaluated_then_fallback_is_blocked(
    tmp_path,
):
    plugin_root = create_harness_plugin(tmp_path / "plugin")
    flow = object.__new__(ReleaseFlow)
    flow.config = SimpleNamespace(
        copilot=SimpleNamespace(model="test-model", timeout=30, fallback_to_cli=True),
        harness_plugin_path=plugin_root,
    )
    flow.local_path = tmp_path
    flow.ledger = RunLedger("harness-session-failure", directory=tmp_path)
    flow.copilot_client = SimpleNamespace(
        create_session=AsyncMock(side_effect=RuntimeError("session rejected"))
    )
    flow.budget_manager = SimpleNamespace(send_and_wait=AsyncMock())
    flow._fallback_copilot_cli = AsyncMock()
    flow._harness_plugin = None
    flow._harness_load_attempted = False

    with pytest.raises(HarnessPluginError, match="session creation failed"):
        await flow.evaluate_and_implement("improve the project")

    flow._fallback_copilot_cli.assert_not_awaited()
    failure = flow.ledger.restore().harness_loads[0]
    assert failure.failure_reason == ("Copilot SDK session creation failed with RuntimeError")


def test_generic_plugin_discovery_and_selected_agent_prompt(tmp_path, monkeypatch):
    from release_flow.harness import discover_plugins, load_plugin

    home = tmp_path / "copilot"
    dah = create_harness_plugin(home / "installed-plugins/_direct/dah")
    other = home / "installed-plugins/market/other"
    (other / "agents").mkdir(parents=True)
    (other / "plugin.json").write_text('{"name":"other","description":"x"}', encoding="utf-8")
    (other / "agents/coder.agent.md").write_text(
        "---\nname: Coder\ndescription: Writes code.\n---\nWrite tests first.", encoding="utf-8"
    )
    broken = home / "installed-plugins/market/broken"
    broken.mkdir(parents=True)
    (broken / "plugin.json").write_text("{", encoding="utf-8")
    monkeypatch.setenv("COPILOT_HOME", str(home))

    plugins = {plugin.name: plugin for plugin in discover_plugins([dah])}
    assert set(plugins) == {"disciplined-ai-harness", "other"}
    assert plugins["disciplined-ai-harness"].dah and not plugins["other"].dah

    generic = load_plugin(other)
    options = generic.session_options("coder")
    assert "Write tests first." in options["system_message"]["content"]
    assert "skill_directories" not in options and "dah" not in options.get("mcp_servers", {})
    with pytest.raises(HarnessPluginError, match="coder"):
        generic.agent("missing")


def _prompts(request):
    from release_flow.backlog import WorkItem
    from release_flow.spec_run import build_prompt, build_spec_prompt

    item = WorkItem(
        "run", "o/r", "spec", "", "specs/feature/prd.md", "", "human", "", "", None, "queued", None
    )
    return build_prompt("o/r", item, request), build_spec_prompt("o/r", item, request)


def test_registered_adapter_not_agent_prefix_chooses_prompt_method():
    from release_flow.harness import HARNESS_ADAPTERS, harness_adapter
    from release_flow.spec_run import SpecRequest

    assert set(HARNESS_ADAPTERS) == {"dah", "generic"}
    default = SpecRequest("x", ("src/**",), ("true",))
    assert default.harness == "dah"
    work, spec = _prompts(default)
    assert "Disciplined AI Harness RPI workflow" in work and "dah new feature --with prd" in spec

    renamed = SpecRequest("x", ("src/**",), ("true",), agent="rpi", spec_agent="prd", harness="dah")
    work, spec = _prompts(renamed)
    assert "Disciplined AI Harness RPI workflow" in work and "Disciplined AI Harness PRD" in spec

    generic = SpecRequest(
        "x", ("src/**",), ("true",), agent="dah-rpi", spec_agent="coder", harness="generic"
    )
    work, spec = _prompts(generic)
    assert "Act as the `dah-rpi` agent" in work and "Disciplined AI Harness" not in work
    assert "Act as the `coder` agent" in spec
    with pytest.raises(HarnessPluginError, match="unknown harness"):
        harness_adapter("other")


def test_stored_requests_without_harness_keep_their_previous_prompts():
    from release_flow.spec_run import SpecRequest

    base = {"spec": "x", "allowed_paths": ["src/**"], "test_command": ["true"]}
    assert SpecRequest.load(json.dumps(base)).harness == "dah"
    legacy = SpecRequest.load(json.dumps({**base, "agent": "coder"}))
    assert legacy.harness == "generic"
    assert "Act as the `coder` agent" in _prompts(legacy)[0]
