# Evaluation: per-run validation deadline

Baseline: product source at `34299ddc58255d9f44359e3ca19fef6d46db4525`.
Candidate: the timeout implementation in this checkout. Both use the same
tests, stubbed repository and agent, a temporary local Git checkout, and real
validation subprocesses (macOS, Python 3.15.2, pytest 8.4.2).

## Reproduce

From the candidate repository root:

```sh
uv run --locked --extra dev pytest -q --tb=short \
  tests/test_spec_run.py tests/test_pilot_cli.py \
  -k 'spec_validation_timeout or spec_enqueue_from_prompt_file'
```

To repeat against unchanged product source, export the baseline into a temporary
directory and overlay just the candidate test fixtures:

```sh
baseline_dir=$(mktemp -d)
git archive 34299ddc58255d9f44359e3ca19fef6d46db4525 | tar -xf - -C "$baseline_dir"
cp tests/test_spec_run.py tests/test_pilot_cli.py "$baseline_dir/tests/"
(cd "$baseline_dir" && uv run --locked --extra dev pytest -q --tb=short \
  tests/test_spec_run.py tests/test_pilot_cli.py \
  -k 'spec_validation_timeout or spec_enqueue_from_prompt_file')
```

## Expected and observed

| Scenario | Expected candidate behavior | Baseline | Candidate |
| --- | --- | --- | --- |
| CLI opt-in | Parse and forward `--test-timeout-seconds 600`. | Fail: unrecognized flag. | Pass. |
| Save, reload, run | Persist 30 seconds, apply it to validation, and wait for approval on success. | Fail: unknown enqueue keyword. | Pass. |
| Invalid intake and saved data | Name the setting; reject before an agent starts. | Fail: enqueue doesn't accept the field; the saved field is ignored. | Pass: six invalid intake values and an invalid saved value rejected. |
| Slow one-token command | Expire at the configured one-second deadline, with no candidate, patch, approval, or publication. | Fail: cannot enqueue with a deadline. | Pass: surfaced the subprocess timeout. |
| Out-of-scope candidate | Keep path checks before validation and publication with 86400 seconds configured. | Fail to configure; the existing no-option path gate has its own regression test. | Pass: path rejected without running validation. |
| Legacy saved request | Keep the same serialized request and approval path, using the controller timeout. | Pass at 1800 seconds and with a constructor override. | Pass in both cases. |

**Paired result:** baseline 2 passed, 11 failed; candidate 13 passed.
SM-001: one verified gap closure. SM-002: zero additional required settings.

The comparison covers the local controller contract, not live model behavior,
GitHub publication, deployment time limits, or cancellation of process trees.
