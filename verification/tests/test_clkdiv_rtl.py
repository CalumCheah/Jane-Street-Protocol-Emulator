"""Run VT-03 divider conformance at 60 MHz against the VT-02 oracle.

The default binding compiles src/pio_clkdiv.sv with Icarus Verilog. Each run
writes its manifest, clock and coverage records, and simulator logs under
runs/clkdiv-rtl/. A mismatch also records the first differing sample in
first_mismatch.json. Set VT03_RESULTS_DIR to redirect the evidence.

To replay a run or use alternate RTL, point VT03_DUT_CONFIG at a saved
run.json or a standalone binding JSON. Relative paths in the binding resolve
from that JSON file's directory.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from verification.benches.clkdiv.scenarios import SCENARIOS, STARTUP_RESET_STIMULUS
from verification.oracles.clkdiv import eligible_tick_edges


ROOT = Path(__file__).resolve().parents[2]
COMMAND = "python -m pytest -q verification/tests/test_clkdiv_rtl.py"

INLINE_DUT_BINDING = {
    "top": "pio_clkdiv",
    "clock_port": "clk",
    "sources": ["src/pio_clkdiv.sv"],
    "simulator": "icarus",
    "version_command": ["iverilog", "-V"],
    "timescale": ["1ns", "1ps"],
    "reset": {
        "port": "rst_n",
        "active_level": 0,
        "kind": "synchronous",
        **STARTUP_RESET_STIMULUS,
    },
}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[scenario.name for scenario in SCENARIOS])
def test_window_schedule_matches_vt02(scenario):
    assert eligible_tick_edges(scenario.snapshots()) == scenario.expected_ticks


def load_binding(config):
    if config is None:
        return validate_binding(INLINE_DUT_BINDING, ROOT)
    if not config.strip():
        raise ValueError("VT03_DUT_CONFIG is empty")
    path = Path(config).resolve()
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError(f"Expected a binding or run record object in {path}")
    return validate_binding(record.get("binding", record), path.parent)


def validate_binding(binding, relative_to):
    if not isinstance(binding, dict):
        raise ValueError("Expected a divider binding object")
    binding = dict(binding)
    for name in ("top", "simulator"):
        if not isinstance(binding.get(name), str) or not binding[name].strip():
            raise ValueError(f"Supply {name} in the divider binding")
    for name in ("sources", "version_command"):
        values = binding.get(name)
        if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v for v in values):
            raise ValueError(f"Supply a nonempty list of strings for {name}")

    for name in ("sources", "includes", "compile_dependencies"):
        paths = binding.get(name, [])
        if not isinstance(paths, list) or any(not isinstance(value, str) or not value for value in paths):
            raise ValueError(f"Supply a list of paths for {name}")
        binding[name] = [str((relative_to / value).resolve()) for value in paths]
        for value in map(Path, binding[name]):
            exists = value.is_dir() if name == "includes" else value.is_file()
            if not exists:
                raise FileNotFoundError(f"Missing authorized {name} entry: {value}")

    clock_port = binding.get("clock_port")
    if not isinstance(clock_port, str) or not clock_port.strip():
        raise ValueError("Supply the actual clock_port in the divider binding")
    reset = binding.get("reset")
    if not isinstance(reset, dict):
        raise ValueError("Supply the authorized reset port, active level, kind, and assertion/release sequence")
    if not isinstance(reset.get("port"), str) or not reset["port"].strip():
        raise ValueError("Supply reset.port")
    if type(reset.get("active_level")) is not int or reset["active_level"] not in (0, 1):
        raise ValueError("reset.active_level must be 0 or 1")
    if reset.get("kind") not in ("synchronous", "asynchronous"):
        raise ValueError("reset.kind must be synchronous or asynchronous")
    first_restart = reset.get("first_restart_edge")
    if type(first_restart) is not int or first_restart < 1:
        raise ValueError("reset.first_restart_edge must be a positive system-edge index")
    events = reset.get("events_ps", [])
    previous_time = -1
    for event in events:
        time = event.get("time")
        if type(time) is not int or time <= previous_time or type(event.get("asserted")) is not bool:
            raise ValueError("reset.events_ps requires increasing integer times and boolean asserted values")
        previous_time = time
    if (not events or events[0]["time"] != 0 or events[-1]["asserted"]
            or not any(event["asserted"] for event in events)):
        raise ValueError("Reset events must start at time zero, assert reset, and end released")
    return binding


def file_digests(paths):
    return {str(path): hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in paths}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def test_clkdiv_rtl(monkeypatch):
    config = os.environ.get("VT03_DUT_CONFIG")
    binding_origin = "INLINE_DUT_BINDING" if config is None else f"VT03_DUT_CONFIG={config!r}"
    try:
        binding = load_binding(config)
    except (OSError, ValueError) as error:
        pytest.fail(f"Cannot use {binding_origin}: {error}", pytrace=False)

    try:
        import cocotb
        from cocotb_tools.runner import get_results, get_runner
    except ImportError as error:
        pytest.fail(f"Cannot run the RTL test with the installed cocotb dependencies: {error}", pytrace=False)

    results_root = Path(os.environ.get("VT03_RESULTS_DIR", ROOT / "runs" / "clkdiv-rtl")).resolve()
    results_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=results_root))
    manifest = {
        "command": COMMAND,
        "workspace": str(ROOT),
        "pytest_node": "test_clkdiv_rtl",
        "binding_origin": binding_origin,
        "binding": binding,
        "rtl_file_sha256": file_digests(binding["sources"] + binding["compile_dependencies"]),
        "verification_file_sha256": file_digests(ROOT / name for name in (
            "docs/rtl-modules/pio_clkdiv.md",
            "verification/oracles/clkdiv.py",
            "verification/benches/clkdiv/bench.py",
            "verification/benches/clkdiv/scenarios.py",
            "verification/tests/test_clkdiv_rtl.py",
        )),
        "python": sys.version,
        "cocotb": cocotb.__version__,
        "result": "running",
    }
    write_json(run_dir / "run.json", manifest)

    try:
        try:
            version = subprocess.run(
                binding["version_command"], cwd=ROOT, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, check=True, timeout=30,
            )
        except FileNotFoundError as error:
            raise RuntimeError(f"Simulator version command is unavailable: {error}") from error
        manifest["simulator_version_output"] = version.stdout.strip()
        runner = get_runner(binding["simulator"])
        build_dir = run_dir / "build"
        build_options = {}
        if "timescale" in binding:
            build_options["timescale"] = tuple(binding["timescale"])
        if "hdl_library" in binding:
            build_options["hdl_library"] = binding["hdl_library"]
        runner.build(
            sources=binding["sources"],
            includes=binding["includes"],
            defines=binding.get("defines", {}),
            parameters=binding.get("parameters", {}),
            build_args=binding.get("build_args", []),
            hdl_toplevel=binding["top"],
            build_dir=build_dir,
            log_file=run_dir / "build.log",
            **build_options,
        )
        monkeypatch.syspath_prepend(str(ROOT))
        results_xml = runner.test(
            hdl_toplevel=binding["top"],
            hdl_toplevel_library=binding.get("hdl_library", "top"),
            hdl_toplevel_lang="verilog",
            test_module="verification.benches.clkdiv.bench",
            elab_args=binding.get("elab_args", []),
            test_args=binding.get("test_args", []),
            plusargs=binding.get("plusargs", []),
            build_dir=build_dir,
            test_dir=run_dir,
            extra_env={"VT03_RUN_DIR": str(run_dir)},
            log_file=run_dir / "simulation.log",
        )
        manifest["junit_xml"] = str(results_xml)
        assert get_results(results_xml) == (1, 0), f"See evidence in {run_dir}"
        with (run_dir / "coverage.jsonl").open(encoding="utf-8") as stream:
            coverage = [json.loads(line) for line in stream]
        assert [row["scenario"] for row in coverage] == [case.name for case in SCENARIOS]
        for case, row in zip(SCENARIOS, coverage, strict=True):
            later_restarts = sum(span.edges for span in case.spans if span.inputs.restart_pulse)
            assert row["scored_edges"] == case.last_edge - later_restarts, case.name
            assert len(row["restart_samples"]) == 1 + later_restarts, case.name
            assert tuple(row["reference_tick_edges"]) == case.expected_ticks, case.name
            assert row["observed_high_count"] == len(case.expected_ticks), case.name
            assert row["mismatches"] == 0, case.name
        manifest["completed_windows"] = len(coverage)
        manifest["scored_edges"] = sum(row["scored_edges"] for row in coverage)
        manifest["result"] = "passed"
    except (Exception, SystemExit) as error:
        manifest["result"] = "failed"
        manifest["failure"] = str(error)
        print(f"VT-03 evidence saved in {run_dir}", file=sys.stderr)
        raise
    finally:
        write_json(run_dir / "run.json", manifest)
