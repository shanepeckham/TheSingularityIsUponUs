---
spec: agentic-sdlc
doc: source
status: measured
---
# Assessment baseline

Measured locally on 2026-12-12. No live agent session or GitHub mutation ran.

## Tests

The initial `.venv/bin/python -m pytest tests test_security.py -q` failed because
pytest was missing. `uv sync --locked --extra dev` then failed because the
lockfile needed updating. The lockfile was left unchanged.

The declared pytest and pytest-asyncio ranges were installed into the existing
virtual environment with `uv pip install --python .venv/bin/python`.

`.venv/bin/python -m pytest tests -q`: 98 collected, 95 passed, 3 failed:

- `tests/test_config.py::TestOperatorConfig::test_model_separation_enforced`
- `tests/test_operator.py::TestOperatorConfigValidation::test_same_model_raises_when_enabled`
- `tests/test_operator.py::TestOperatorInit::test_init_enforces_model_separation`

All failures expect model-separation exceptions; implementation now warns.

`.venv/bin/python -m pytest test_security.py -q`: collection failed because
`from core import ...` cannot resolve the removed top-level module.

## Mocked release-gate probes

An in-memory `ReleaseFlow.__new__` instance used mocked Copilot, git, GitHub,
CI, build, and Operator methods. No repository files or external resources
were changed by these probes.

- Failed CI returned `success=True`, `merged=False`.
- Passing CI with a failed build and a FAIL judge returned `merged=True`.
  The judge received neither `summary` nor `files_changed`.
- A mocked GitHub merge response with `merged=False` was reported as `True`
  by `merge_pull_request`.

## Runtime and plugin

The installed Copilot SDK is 0.1.22. Its `SessionConfig` annotations include
`custom_agents`, `skill_directories`, `mcp_servers`, `hooks`,
`on_permission_request`, and `on_user_input_request`.
The current release-flow sessions configure only the working directory and
optional model. Annotation inspection is not an integration test.

`copilot` was not found on PATH. SDK startup, authentication, plugin loading
in a child session, usage events, and billing were not tested.

The supplied plugin includes PRD/RPI agent definitions, skills, hooks, MCP,
and a direct Python entry point. Its budget module estimates instruction
tokens using `ceil(characters / 4)`; it is not a runtime spending ledger.

No files were found under the repository's `.github` directory.

Git history check, 2026-12-12: `git log --format=%B | grep -c '^Refs:'` returned 0 across 37 commits.
