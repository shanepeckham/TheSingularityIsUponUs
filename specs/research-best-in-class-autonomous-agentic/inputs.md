---
spec: research-best-in-class-autonomous-agentic
doc: inputs
status: draft
---
# Inputs: Research Best In Class Autonomous Agentic

## Sources

- SRC-001: Operator request, 2026-12-19; verbatim below.
- SRC-002: Controller's implementation scope in the task instructions, 2026-12-19.
- SRC-003: Release Flow checkout, 2026-12-19; `README.md`, `release_flow/harness.py`, `release_flow/spec_run.py`, and `tests/test_spec_run.py`.

### Operator request (verbatim)

```text
Research best in class autonomous agentic SDLC frameworks compared to this one, create a plan for gaps identified that will improve this framework. Implement the changes with code and include tests, evaluation and documentation. The goal, make this framework a powerful, extendible, flexible and configurable framework that remains easy to use.
```

## Inputs

- IN-001 [validated] (SRC-001): Research best-in-class autonomous agentic SDLC frameworks and compare them with Release Flow.
- IN-002 [validated] (SRC-001): Create an improvement plan for gaps identified by the comparison.
- IN-003 [validated] (SRC-001): Implement the selected improvements to Release Flow in working code; delivery requires at least 1 implemented gap closure, not a report alone.
- IN-004 [validated] (SRC-001): Include tests that verify the changed framework behavior.
- IN-005 [validated] (SRC-001): Include an evaluation of the implemented gap closures.
- IN-006 [validated] (SRC-001): Include user documentation for the changed framework.
- IN-007 [validated] (SRC-001): Improve Release Flow's capabilities, extensibility, flexibility, and operator configuration while keeping it easy to use.
- IN-008 [validated] (SRC-002): Implementation changes are limited to `release_flow/**`, `tests/**`, `README.md`, and `docs/**`.
- IN-009 [validated] (SRC-003): The default spec-run path works with the default harness and model choices; it requires 0 additional setup settings relative to the documented setup.
- IN-010 [validated] (SRC-003): The spec-run controller owns workspace isolation, path and file checks, validation, budgets, approvals, and publication rather than delegating those checks to the harness adapter.
