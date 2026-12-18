---
spec: run-models-and-blockers
doc: inputs
status: draft
---
# Inputs: Run Models And Blockers

<!-- One fact, need, constraint, or quote per item. No solutions. -->

## Sources

- SRC-001: Product owner request and structured decisions, 2026-12-18; [request](sources/request.md).
- SRC-002: Probes of the blocked Pocket-Mutator run, the dashboard, and Copilot SDK 1.0.35, 2026-12-18; [probes](sources/probes.md).

## Inputs

- IN-001 [validated] (SRC-001): The product owner says run "1 more creature is blocked and I cannot see the status of why it is blocked".
- IN-002 [validated] (SRC-001): The product owner says the blocked status "needs to be clear in the UI".
- IN-003 [validated] (SRC-001): The product owner says "I still cannot select the model I want to use".
- IN-004 [validated] (SRC-001): The product owner wants "the option to use a model per stage".
- IN-005 [validated] (SRC-001): The product owner wants to "select CoPilot Fusion so that the best model can be automatically selected".
- IN-006 [validated] (SRC-001): Model choice granularity is "Per session: Spec, Implement (research→test), Review".
- IN-007 [validated] (SRC-001): The default for new runs is "Copilot Fusion · high for all stages".
- IN-008 [validated] (SRC-001): The per-file limit decision is "Keep 1 MiB default, add a per-run max file size in Budget settings".
- IN-009 [validated] (SRC-002): The blocked run stopped at the Test stage with the reason "Changes must be regular files of at most 1 MiB".
- IN-010 [validated] (SRC-002): The failing path is `src/assets/psalidognathus-superbus.glb` at 9656532 bytes.
- IN-011 [validated] (SRC-002): The gate error message names no path and no size.
- IN-012 [validated] (SRC-002): The run detail page shows the reason only in the "Status and actions" side panel.
- IN-013 [validated] (SRC-002): The dashboard offers "Resume with limits" for the blocked run, and resuming re-checks the same saved tree.
- IN-014 [validated] (SRC-002): The blocked run's next action reads "Inspect the saved evidence, then resolve the issue before resuming."
- IN-015 [validated] (SRC-002): `/api/setup` returns 25 model IDs.
- IN-016 [validated] (SRC-002): The New run Model field is a free-text input with a datalist and the placeholder "Copilot default".
- IN-017 [validated] (SRC-002): Spec, implement, and review sessions all receive one model value.
- IN-018 [validated] (SRC-002): SDK 1.0.35 marks Copilot Fusion "Experimental".
- IN-019 [validated] (SRC-002): Copilot Fusion tiers are `standard`, `high`, and `max`, applied with `set_fusion_tier` to a session whose model is `fusion` or `auto`.
- IN-020 [validated] (SRC-002): `fusion` does not appear in the SDK model list.
- IN-021 [validated] (SRC-002): A live Fusion session at tier `high` answered a prompt using `gpt-6-luna`.
- IN-022 [validated] (SRC-002): After a Fusion turn the session reports model `auto` in `session.model_change`.
- IN-023 [validated] (SRC-002): The dashboard records the latest model event as the confirmed model.
- IN-024 [validated] (SRC-002): The per-file size limit is 1 MiB (1048576 bytes).
