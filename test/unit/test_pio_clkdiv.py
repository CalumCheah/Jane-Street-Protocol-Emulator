# Unit tests for pio_clkdiv (src/pio_clkdiv.sv).
# Spec: docs/rtl-modules/pio_clkdiv.md. The SM runs on average once every
# INT + FRAC/256 system cycles (INT = 0 means 65,536); periods differ by at
# most one cycle; RESTART clears the divider so the first SM cycle is the
# first cycle after the restart edge.

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time

PERIOD_NS = 10


async def start(dut, div_int=1, div_frac=0):
    cocotb.start_soon(Clock(dut.clk, PERIOD_NS, unit="ns").start())
    dut.run.value = 0
    dut.restart_pulse.value = 0
    dut.div_int.value = div_int
    dut.div_frac.value = div_frac
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1


async def reconfigure(dut, div_int, div_frac):
    """Stop, set new divider values, then RESTART and run."""
    await FallingEdge(dut.clk)
    dut.run.value = 0
    dut.div_int.value = div_int
    dut.div_frac.value = div_frac
    await restart_and_run(dut)


async def restart_and_run(dut):
    """RESTART and run, as pio_sm does: restart_pulse in the last stopped
    cycle, run (registered RUNNING) from the next cycle on."""
    dut.restart_pulse.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.restart_pulse.value = 0
    dut.run.value = 1


async def sample(dut, n):
    """sm_en for the next n cycles, starting with the current one."""
    out = []
    for _ in range(n):
        await ReadOnly()
        out.append(int(dut.sm_en.value))
        await RisingEdge(dut.clk)
    return out


def enables(trace):
    return [t for t, e in enumerate(trace) if e]


def expected_positions(div_int, div_frac, k_max):
    """Cycle of the k-th sm_en, counted from the first (k = 0)."""
    i = div_int if div_int else 65536
    return [k * i + (k * div_frac) // 256 for k in range(k_max)]


@cocotb.test()
async def test_every_cycle_at_int1(dut):
    await start(dut, 1, 0)
    assert await sample(dut, 5) == [0] * 5, "sm_en while not running"
    await restart_and_run(dut)
    assert await sample(dut, 50) == [1] * 50


@cocotb.test()
async def test_integer_periods(dut):
    await start(dut)
    for div_int in (2, 3, 7, 100):
        await reconfigure(dut, div_int, 0)
        trace = await sample(dut, 10 * div_int)
        assert enables(trace) == list(range(0, 10 * div_int, div_int)), f"INT {div_int}"


@cocotb.test()
async def test_fractional_positions(dut):
    """The k-th enable is at k*INT + floor(k*FRAC/256): average INT + FRAC/256,
    periods INT or INT + 1."""
    await start(dut)
    for div_int, div_frac in ((1, 128), (2, 85), (3, 1), (1, 255), (5, 200), (4, 64)):
        await reconfigure(dut, div_int, div_frac)
        want = expected_positions(div_int, div_frac, 300)
        trace = await sample(dut, want[-1] + 1)
        got = enables(trace)
        assert got == want, f"INT {div_int} FRAC {div_frac}: first mismatch at enable " \
            f"{next(k for k, (a, b) in enumerate(zip(got, want)) if a != b)}"
        gaps = {b - a for a, b in zip(got, got[1:])}
        assert gaps <= {div_int, div_int + 1}, f"gaps {gaps}"


@cocotb.test(timeout_time=5, timeout_unit="ms")
async def test_int0_is_65536(dut):
    await start(dut, 0, 0)
    await restart_and_run(dut)
    await RisingEdge(dut.sm_en)     # first enable: rises with run, mid-cycle
    times = []
    for _ in range(3):
        await RisingEdge(dut.sm_en)
        times.append(get_sim_time(unit="ns"))
    periods = {(b - a) / PERIOD_NS for a, b in zip(times, times[1:])}
    assert periods == {65536}, f"periods {periods}"


@cocotb.test()
async def test_first_cycle_after_restart(dut):
    """RESTART mid-period: sm_en on the first cycle after, and the fractional
    pattern starts over."""
    await start(dut, 3, 128)
    await restart_and_run(dut)
    await sample(dut, 5)                        # part-way through a period
    await FallingEdge(dut.clk)
    dut.restart_pulse.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.restart_pulse.value = 0
    want = expected_positions(3, 128, 20)
    trace = await sample(dut, want[-1] + 1)
    assert enables(trace) == want


@cocotb.test()
async def test_pause_holds_phase(dut):
    """run low freezes the divider; on resume it continues where it stopped."""
    await start(dut, 4, 0)
    await restart_and_run(dut)
    trace = await sample(dut, 6)                # enables at 0 and 4; now 2 into a period
    assert enables(trace) == [0, 4]
    await FallingEdge(dut.clk)
    dut.run.value = 0
    assert await sample(dut, 10) == [0] * 10
    await FallingEdge(dut.clk)
    dut.run.value = 1
    trace = await sample(dut, 8)
    assert enables(trace) == [2, 6], f"resumed enables {enables(trace)}"


@cocotb.test()
async def test_change_applies_at_next_period(dut):
    await start(dut, 2, 0)
    await restart_and_run(dut)
    trace = await sample(dut, 3)                # enables at 0, 2
    assert enables(trace) == [0, 2]
    await FallingEdge(dut.clk)
    dut.div_int.value = 5                       # the current 2-cycle period runs out first
    trace = await sample(dut, 12)               # index 0 is the cycle after the enable at 2
    assert enables(trace) == [1, 6, 11], f"{enables(trace)}"
