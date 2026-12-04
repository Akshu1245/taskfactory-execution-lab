You are writing the acceptance tests for a NEW feature that is specified in SPEC.md but is NOT yet
implemented in this repository. You must not implement it.
- Write exactly one new file: {test_dir}/test_feature_{slug}.py (pytest, offline, deterministic).
- Test every rule in SPEC.md, including edge cases and the exact error types it names.
  At least 5 test functions. Prefer behaviour checks over internal details.
- When SPEC.md states an exact output, message, error text or return value, assert it exactly
  (e.g. `pytest.raises(X, match=...)`, compare CLI output). Vague assertions let wrong code pass.
- Use only the public API named in SPEC.md plus the library's existing public API.
- Follow the style of the existing tests in {test_dir} (e.g. click.testing.CliRunner for CLIs).
- Do not modify any other file.
