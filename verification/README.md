# Verification

From the repository root, install the test dependencies and run the verification suites. Put Icarus Verilog on `PATH` for simulator-backed tests.

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q verification/tests
```

List available cases with `python -m pytest --collect-only -q verification/tests`. Pass a file path to run one suite, or use `-k` to filter by test name.

- [tests/](tests/) contains the pytest entry points and suite-specific options.
- [benches/](benches/) contains simulator benches and stimulus, grouped by module.
- [oracles/](oracles/) contains independent reference models.
