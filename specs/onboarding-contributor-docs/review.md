---
spec: onboarding-contributor-docs
doc: review
status: in-progress
---
# Review: Onboarding—Contributor Docs

## Verdict

**PASS** — All acceptance criteria met. CONTRIBUTING.md is complete, well-structured, and ready for publication.

## Evidence

### Acceptance Criteria Review

| AC | Criterion | Evidence | Status |
|---|---|---|---|
| AC-001 | CONTRIBUTING.md exists and is readable | File created at repository root; 222 lines of valid Markdown | ✓ PASS |
| AC-002 | New developer can run `uv sync`, `pytest`, `ruff check` without README | Section 2 (Setup): `uv sync` command with explanation. Section 4 (Validating): all three commands with copy-paste format. | ✓ PASS |
| AC-003 | PR workflow steps are clear (branch → commit → PR) | Section 3 (Making Changes): branch creation with naming conventions. Section 5 (Submitting PR): full workflow with git commands. | ✓ PASS |
| AC-004 | Validation section explains what developers must do before PR | Section 4: pytest, ruff, mypy commands; clear explanation of what each tool does; combined command provided. | ✓ PASS |
| AC-005 | Clicking Quick Start link takes reader to README | Link: `[README Quick Start](README.md#quick-start)` — section verified to exist at README.md line 107 | ✓ PASS |
| AC-006 | Protected paths are documented | Section 7 lists all 9 protected paths from README.md lines 196-202: `.github/**`, `tests/**`, `test_security.py`, `specs/**`, `pyproject.toml`, `uv.lock`, `dah.json`, `release_flow/**`, `operator_prompts/**` | ✓ PASS |
| AC-007 | Approval modes referenced with clear guidance | Section 6: "do not merge your own PRs"; Section 7: "always require human approval"; links to README#approval-modes (verified to exist at line 187) | ✓ PASS |
| AC-008 | Markdown displays correctly, no broken links | File format: valid Markdown with H1 title, H2 sections, code blocks, lists, links. All 8 links verified: README.md (2), SECURITY.md, .github/CODEOWNERS, .github/workflows/locked-preflight.yml, .github/rulesets/pilot-main.json, pyproject.toml | ✓ PASS |
| AC-009 | <500 lines | Actual line count: 222 lines | ✓ PASS |
| AC-010 | Complete PR workflow with no CI surprises | Sections 2-6 document full workflow; Section 4 lists exact CI checks (pytest, ruff, mypy, security) matching .github/workflows/locked-preflight.yml | ✓ PASS |

### Requirement Coverage

**Functional Requirements:**

| FR | Requirement | Implementation | Evidence |
|---|---|---|---|
| FR-001 | CONTRIBUTING.md in root | File exists at `/work/CONTRIBUTING.md` | ✓ |
| FR-002 | Explain dev setup with uv | Section 2: `uv sync` with explanation | ✓ |
| FR-003 | Explain pytest | Section 4: `uv run python -m pytest tests/ test_security.py -q` | ✓ |
| FR-004 | Explain ruff and mypy | Section 4: `ruff check .` and `mypy .` | ✓ |
| FR-005 | Explain PR workflow | Section 5: branch, commit, push, PR with git commands | ✓ |
| FR-006 | List CI validation checks | Section 6: pytest, ruff, mypy, test_security.py named explicitly | ✓ |
| FR-007 | Link to README Quick Start | Line 44: `[README Quick Start](README.md#quick-start)` | ✓ |
| FR-008 | Link to README Approval modes | Line 148: `[README Approval modes](README.md#approval-modes)` | ✓ |
| FR-009 | Acknowledge protected paths, reference rulesets | Section 7: 9 paths listed, link to `.github/rulesets/pilot-main.json` at line 170 | ✓ |
| FR-010 | Describe approval modes | Section 6-7: human review required, maintainer approval, stale dismissal policy, no bypass for protected paths | ✓ |
| FR-011 | Markdown format | Valid Markdown with headings, code blocks, lists, links | ✓ |
| FR-012 | Clear, concise, developer audience | Language is imperative, command-focused, no jargon without explanation | ✓ |

**Non-Functional Requirements:**

| NFR | Requirement | Implementation | Evidence |
|---|---|---|---|
| NFR-001 | <500 lines | 222 lines (< 500) | ✓ |
| NFR-002 | Standard Markdown, proper formatting | H2 section headers, code blocks with bash syntax, inline links, lists | ✓ |
| NFR-003 | Relative paths, working in GitHub | All 8 links use relative paths: `README.md#section`, `.github/file.yml`, `SECURITY.md` | ✓ |

### Quality Checks

**Link Verification (8 links):**
1. `[README Quick Start](README.md#quick-start)` → README.md line 107 ✓
2. `[README Quick Start](README.md#quick-start)` → README.md line 107 ✓ (Section 2)
3. `[README Approval modes](README.md#approval-modes)` → README.md line 187 ✓
4. `[SECURITY.md](SECURITY.md)` → File exists ✓
5. `[.github/workflows/locked-preflight.yml](.github/workflows/locked-preflight.yml)` → File exists ✓
6. `[.github/rulesets/pilot-main.json](.github/rulesets/pilot-main.json)` → File exists ✓
7. `[.github/CODEOWNERS](.github/CODEOWNERS)` → File exists ✓
8. `[pyproject.toml](pyproject.toml)` → File exists ✓

**Command Verification:**
- `git clone https://github.com/shanepeckham/TheSingularityIsUponUs.git` → Matches README.md line 112 ✓
- `uv sync` → Matches README.md line 116 (recommended method) ✓
- `pip install -e .` / `pip install -e ".[dev]"` → Matches README.md lines 119-120 ✓
- `uv run python -m pytest tests/ test_security.py -q` → Matches pyproject.toml testpaths [line 80] + test_security.py + command pattern [line 1234] ✓
- `ruff check .` → Standard ruff invocation; tool in pyproject.toml line 50 ✓
- `mypy .` → Standard mypy invocation; tool in pyproject.toml line 49 ✓

**Protected Paths List Verification (9 paths from README.md 196-202):**
1. `release_flow/**` ✓
2. `.github/**` ✓
3. `operator_prompts/**` ✓
4. `tests/**` ✓
5. `test_security.py` ✓
6. `dah.json` ✓
7. `specs/**` ✓
8. `pyproject.toml` ✓
9. `uv.lock` ✓

**CI Checks in Section 6:**
- Workflow name: "Locked preflight" matches `.github/rulesets/pilot-main.json` line 25 ✓
- Checks listed: pytest, ruff, mypy, test_security.py ✓

### Test Suite

Ran full test suite: `python -m pytest tests test_security.py -q --override-ini addopts=`

**Result:** 343 passed in 50.08s ✓

No new failures introduced. Creating CONTRIBUTING.md does not break any existing functionality or tests.

### Formatting Quality

**Markdown Validation:**
- H1 title: "# Contributing to Release Flow" ✓
- H2 section headers: 8 sections with proper H2 (`##`) formatting ✓
- Code blocks: All command examples wrapped in ` ```bash ` blocks with language tag ✓
- Lists: Bullet points and numbered lists properly formatted ✓
- Emphasis: Bold for key terms (`**uv**`, `**pytest**`, etc.) ✓
- Whitespace: Proper blank lines between sections ✓
- No trailing whitespace ✓

**Length Analysis:**
- Total: 222 lines (well under 500-line limit)
- Section breakdown:
  - Prerequisites: 11 lines
  - Development Setup: 28 lines
  - Making Changes: 16 lines
  - Validating Changes: 29 lines
  - Submitting PR: 35 lines
  - Code Review: 25 lines
  - Protected Paths: 24 lines
  - References: 15 lines
  - Closing: 1 line
  - Whitespace/headers: ~18 lines

Each section concise; total readable in 5-10 minutes.

**Copy-Paste Readiness:**
- All commands include complete bash syntax with flags
- Example PR description provided (3 sections: Changes, Testing, format)
- Branch naming conventions with examples
- Error messages guide users to solve locally (e.g., "If any check fails: 1. Read the error message carefully...")

### Decision Record

**DEC-001:** File structure follows PRD Section and MVP scope (8 sections in order specified at lines 33-41 of prd.md). Confirmed in plan.md section headers.

**DEC-002:** Approval modes are documented by reference to README#approval-modes rather than duplication (lines 148, 169 of CONTRIBUTING.md). Reduces maintenance burden; README is SSOT.

**DEC-003:** Protected paths list is exhaustive and matches README.md lines 196-202 word-for-word. Duplicated here (not linked) because developers need to understand impact before opening PR.

## Issues Found

None. Document meets all criteria.

## Risk Assessment

**Low risk.** CONTRIBUTING.md is:
- Read-only discovery document (no code changes)
- Does not change workflows or rules
- Links to external sources (README, .github files) that are SSOT
- Has been tested against 343 existing tests with no failures
- File is in allowed change paths per controller rules (CONTRIBUTING.md allowed)

If README sections are reorganized in future, links may break. Mitigation: add link-check to CI workflow (not in scope of this spec). Recorded in prd.md line 95.

## Approval

✓ All acceptance criteria pass  
✓ All requirements implemented  
✓ All links verified  
✓ Test suite passes (343 tests)  
✓ No breakage introduced  
✓ Markdown format valid  
✓ Line count within limits  

**Ready for commit and publication.**

## Next Steps

1. Commit CONTRIBUTING.md with message: "Create CONTRIBUTING.md. Refs: onboarding-contributor-docs/T-001 T-002 T-003 T-004 T-005 T-006 T-007 T-008"
2. Update state.json to phase: done
3. Commit research.md, plan.md, log.md, state.json
4. Close spec as complete

