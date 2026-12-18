# Probes, 2026-12-18

## Blocked run 8aa2c00a9d6a48dd981cc10a089d64d6 ("1 more creature", Pocket-Mutator)

- `MissionControl.summary` reports status `blocked`, stage `Test`, reason "Changes must be regular files of at most 1 MiB", next action "Inspect the saved evidence, then resolve the issue before resuming."
- Stage note: "Checking candidate paths. The run stopped here; see the blocker or lane status."
- Diff of the saved workspace tree against base `467b54c` lists 14 changed paths. One fails the gate: `src/assets/psalidognathus-superbus.glb`, mode 100644, blob, 9656532 bytes.
- The gate is `release_flow/spec_run.py:1542-1543`; `_MAX_FILE_BYTES = 1024 * 1024` at `release_flow/spec_run.py:53`. The error message names no path or size.
- The run detail page shows the reason only in the "Status and actions" side panel. No "Candidate diff" artifact exists for the run.
- The dashboard offers "Resume with limits" for this run. Resuming re-checks the same saved tree.

## Model selection

- `/api/setup` returns 25 model IDs including `auto`.
- The New run form renders Model as `<input list="available-models" placeholder="Copilot default">` (`release_flow/web/index.html:78-79`): a free-text field with a datalist, not a dropdown.
- `copilot_factory` (`release_flow/spec_run.py:716-731`) builds the spec, implement and review agents with one model: `request.model or default_model`.
- SDK 1.0.35 `create_session` takes `model` but no Fusion tier. `CopilotSession.set_fusion_tier("standard"|"high"|"max")` applies a tier to a session whose model is `fusion` or `auto`. The SDK marks Fusion "Experimental".
- `fusion` is not in `list_models()` output.
- Live call, 2026-12-18: session created with model `fusion`, `set_fusion_tier("high")` returned `pending`, prompt "Reply with exactly: OK" returned "OK". Events: `session.start` selected_model `auto`; `assistant.usage` model `gpt-6-luna`; then `session.model_change` new_model `auto`.
- `_record_sdk_activity` (`release_flow/spec_run.py:468-479`) records the latest of these as the confirmed model, so a Fusion run would end showing `auto`.
