# Log: Run Models And Blockers

<!-- One entry per task, newest last:
## YYYY-MM-DD T-001
- Change: ... Checks: `<test>` failed first, then passed; `<command>` passed. Deviation: none or DEC-...
-->

## 2026-12-18 T-001
- Change: the file gate collects every oversized or irregular file, saves a `file_block` checkpoint, and raises `FileSizeError` (code `file_size`). Checks: `test_file_gate_names_every_oversized_or_irregular_file_and_saves_the_block` fails against the old generic error, then passed. Deviation: none.
