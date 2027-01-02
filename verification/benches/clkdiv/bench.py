"""Compare the divider's settled pre-edge RTL samples with VT-02."""

import json
import os
from collections import deque
from dataclasses import asdict
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, Timer
from cocotb.utils import get_sim_steps

from verification.oracles.clkdiv import SYSTEM_CLOCK_HZ, ClockDivider, DividerInputs

from .scenarios import SCENARIOS


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


class SystemClock:
    def __init__(self, port):
        self.port = port
        self.steps_per_second = get_sim_steps(1, unit="sec")
        self.half_period_denominator = 2 * SYSTEM_CLOCK_HZ
        if self.steps_per_second < 2 * self.half_period_denominator:
            raise ValueError("Sim precision must allow one settled sample step before each rise")
        self.edge = 1
        self.now = 0
        self.port.value = 0

    def transition_time(self, half_cycle):
        # Round absolute times to nearest simulator step, with ties rounded up.
        return (
            half_cycle * self.steps_per_second + self.half_period_denominator // 2
        ) // self.half_period_denominator

    def rising_time(self, edge):
        return self.transition_time(2 * edge - 1)

    async def sample_point(self):
        sample_time = self.rising_time(self.edge) - 1
        await Timer(sample_time - self.now, unit="step")
        self.now = sample_time
        await ReadOnly()

    async def cycle(self):
        rising = self.rising_time(self.edge)
        falling = self.transition_time(2 * self.edge)
        await Timer(rising - self.now, unit="step")
        self.port.value = 1
        await Timer(falling - rising, unit="step")
        self.port.value = 0
        self.now = falling
        self.edge += 1


def reset_schedule(reset, clock):
    events = []
    for event in reset["events_ps"]:
        step, remainder = divmod(event["time"] * clock.steps_per_second, 10**12)
        if remainder:
            raise ValueError(f"Reset event {event} cannot be represented at simulator precision")
        level = reset["active_level"] if event["asserted"] else 1 - reset["active_level"]
        events.append((step, level))

    first_restart = reset["first_restart_edge"]
    if events[-1][0] >= clock.rising_time(first_restart) - 1:
        raise ValueError("Reset must be released before the first RESTART sample")
    event_times = {step for step, _ in events}
    sampled_active = False
    event_index = 0
    for edge in range(1, first_restart):
        rising = clock.rising_time(edge)
        if rising in event_times:
            raise ValueError("Schedule reset transitions away from rising edges")
        while event_index + 1 < len(events) and events[event_index + 1][0] < rising:
            event_index += 1
        sampled_active |= events[event_index][1] == reset["active_level"]
    if reset["kind"] == "synchronous" and not sampled_active:
        raise ValueError("Synchronous reset must be asserted at a rising edge before RESTART")
    return events


async def drive_reset(port, events):
    previous_time = 0
    for time, level in events:
        if time > previous_time:
            await Timer(time - previous_time, unit="step")
        port.value = level
        previous_time = time


class DividerPorts:
    def __init__(self, dut):
        self.run = dut.run
        self.restart = dut.restart_pulse
        self.integer = dut.div_int
        self.fraction = dut.div_frac
        self.enable = dut.sm_en

    def drive(self, inputs):
        self.run.value = int(inputs.run)
        self.restart.value = int(inputs.restart_pulse)
        self.integer.value = inputs.div_int
        self.fraction.value = inputs.div_frac

    def sample(self):
        return DividerInputs(
            bool(int(self.run.value)),
            bool(int(self.restart.value)),
            int(self.integer.value),
            int(self.fraction.value),
        ), str(self.enable.value)


async def score_window(scenario, ports, clock, run_dir, reset_port, inactive_level):
    reference = ClockDivider()
    history = deque(maxlen=16)
    restarts = []
    tick_edges = []
    int_zero_ticks = []
    scored_edges = stopped_edges = observed_highs = mismatches = 0
    previous_drive = None
    first_system_edge = clock.edge

    for edge, drive in enumerate(scenario.snapshots()):
        if drive is not previous_drive:
            ports.drive(drive)
            previous_drive = drive
        await clock.sample_point()
        if edge == 0:
            assert int(reset_port.value) == inactive_level, "Reset is active at RESTART"
        inputs, raw = ports.sample()
        assert inputs == drive, f"{scenario.name} edge {edge}: driven {drive}, sampled {inputs}"
        eligible = reference.step(inputs)
        sample = (edge, clock.edge, clock.now, inputs, eligible, raw)
        history.append(sample)

        if inputs.restart_pulse:
            restarts.append(sample_record(sample))
        else:
            scored_edges += 1
            stopped_edges += not inputs.run
            observed_highs += raw == "1"
            if eligible:
                tick_edges.append(edge)
                if inputs.div_int == 0 and raw == "1":
                    int_zero_ticks.append({
                        "elapsed_clocks_from_e0": edge - 1,
                        "reference_phase_after_tick": reference.phase,
                    })
            if raw != ("1" if eligible else "0"):
                mismatches += 1
                trace = run_dir / "first_mismatch.json"
                if mismatches == 1 and not trace.exists():
                    write_json(trace, {
                        "scenario": scenario.name,
                        "scenario_spans_after_initial_restart": [asdict(span) for span in scenario.spans],
                        "first_difference": sample_record(sample),
                        "recent_pre_edge_samples": [sample_record(item) for item in history],
                        "restart_samples_through_first_difference": restarts,
                        "replay_manifest": str(run_dir / "run.json"),
                        "replay_command": "python -m pytest -q verification/tests/test_clkdiv_rtl.py",
                    })
        await clock.cycle()

    assert tuple(tick_edges) == scenario.expected_ticks, f"{scenario.name}: VT-02 and scenario schedule disagree"
    return {
        "scenario": scenario.name,
        "first_system_edge": first_system_edge,
        "last_edge": scenario.last_edge,
        "scored_edges": scored_edges,
        "stopped_edges": stopped_edges,
        "reference_tick_edges": tick_edges,
        "observed_high_count": observed_highs,
        "matched_int_zero_ticks": int_zero_ticks,
        "restart_samples": restarts,
        "mismatches": mismatches,
    }


def sample_record(sample):
    edge, system_edge, time, inputs, eligible, raw = sample
    return {
        "edge": edge,
        "system_edge": system_edge,
        "sample_time_steps": time,
        "inputs": asdict(inputs),
        "expected_eligibility": int(eligible),
        "raw_sm_en": raw,
    }


@cocotb.test()
async def divider_conformance(dut):
    run_dir = Path(os.environ["VT03_RUN_DIR"])
    binding = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["binding"]
    reset = binding["reset"]
    clock = SystemClock(getattr(dut, binding["clock_port"]))
    reset_port = getattr(dut, reset["port"])
    events = reset_schedule(reset, clock)
    ports = DividerPorts(dut)
    ports.drive(DividerInputs(False, False, 0, 0))
    write_json(run_dir / "clock.json", {
        "system_clock_hz": SYSTEM_CLOCK_HZ,
        "simulator_steps_per_second": clock.steps_per_second,
        "initial_clock_level": 0,
        "transition_rounding": "nearest step from ideal absolute time, ties up",
        "sample_steps_before_rising": 1,
        "first_rising_times_steps": [clock.rising_time(edge) for edge in range(1, 7)],
        "first_falling_times_steps": [clock.transition_time(2 * edge) for edge in range(1, 7)],
        "reset_port": reset["port"],
        "reset_kind": reset["kind"],
        "reset_active_level": reset["active_level"],
        "reset_events_steps_and_levels": events,
        "first_restart_system_edge": reset["first_restart_edge"],
    })
    reset_port.value = events[0][1]
    reset_task = cocotb.start_soon(drive_reset(reset_port, events[1:]))
    while clock.edge < reset["first_restart_edge"]:
        await clock.cycle()

    mismatches = 0
    with (run_dir / "coverage.jsonl").open("w", encoding="utf-8") as coverage:
        for scenario in SCENARIOS:
            result = await score_window(
                scenario, ports, clock, run_dir, reset_port, 1 - reset["active_level"],
            )
            coverage.write(json.dumps(result) + "\n")
            coverage.flush()
            mismatches += result["mismatches"]
    await reset_task
    assert not mismatches, f"{mismatches} differing pre-edge samples. See {run_dir / 'first_mismatch.json'}"
