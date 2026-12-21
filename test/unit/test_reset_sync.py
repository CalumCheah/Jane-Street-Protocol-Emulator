# Unit tests for reset_sync (src/reset_sync.v), toplevel is the module itself.
# Spec: docs/rtl-modules/reset_sync.md. rst_n_out asserts as soon as rst_n_in
# falls and releases two clk edges after rst_n_in rises.

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer

PERIOD_NS = 10


def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, PERIOD_NS, unit="ns").start())


async def out_after_edge(dut):
    await RisingEdge(dut.clk)
    await ReadOnly()
    return int(dut.rst_n_out.value)


async def run_out_of_reset(dut):
    """Hold reset, release it, and wait until rst_n_out is high."""
    dut.rst_n_in.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst_n_in.value = 1
    await ClockCycles(dut.clk, 3)
    await ReadOnly()
    assert int(dut.rst_n_out.value) == 1


@cocotb.test()
async def test_assert_without_clock(dut):
    """rst_n_out goes low with rst_n_in even while the clock is stopped."""
    dut.clk.value = 0
    dut.rst_n_in.value = 0
    await Timer(1, unit="ns")
    assert int(dut.rst_n_out.value) == 0


@cocotb.test()
async def test_release_after_two_edges(dut):
    """Release reaches rst_n_out on the second clk edge after rst_n_in rises."""
    start_clock(dut)
    dut.rst_n_in.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst_n_in.value = 1
    assert await out_after_edge(dut) == 0, "released after 1 edge (too early)"
    assert await out_after_edge(dut) == 1, "not released after 2 edges"
    for _ in range(5):
        assert await out_after_edge(dut) == 1, "did not stay released"


@cocotb.test()
async def test_async_assert_mid_cycle(dut):
    """Asserting rst_n_in between edges pulls rst_n_out low at once."""
    start_clock(dut)
    await run_out_of_reset(dut)
    await FallingEdge(dut.clk)
    await Timer(1, unit="ns")
    dut.rst_n_in.value = 0
    await Timer(1, unit="ns")         # still before the next rising edge
    assert int(dut.rst_n_out.value) == 0
    for _ in range(3):
        assert await out_after_edge(dut) == 0, "released while rst_n_in is low"


@cocotb.test()
async def test_short_glitch(dut):
    """A reset pulse shorter than a cycle still gives a full synchronized reset."""
    start_clock(dut)
    await run_out_of_reset(dut)
    await FallingEdge(dut.clk)
    await Timer(1, unit="ns")
    dut.rst_n_in.value = 0
    await Timer(2, unit="ns")         # pulse ends before the next rising edge
    assert int(dut.rst_n_out.value) == 0
    dut.rst_n_in.value = 1
    assert await out_after_edge(dut) == 0, "released after 1 edge (too early)"
    assert await out_after_edge(dut) == 1, "not released after 2 edges"
