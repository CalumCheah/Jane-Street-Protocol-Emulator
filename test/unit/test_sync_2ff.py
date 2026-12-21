# Unit tests for sync_2ff (src/sync_2ff.v), toplevel is the module itself.
# Spec: docs/rtl-modules/sync_2ff.md. Both flops clear to 0 asynchronously
# from rst_n; q1 is d one edge late, q2 two edges late.

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer

PERIOD_NS = 10


def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, PERIOD_NS, unit="ns").start())


async def reset(dut, d=0):
    dut.d.value = d
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1


@cocotb.test()
async def test_reset_values(dut):
    """Both stages read 0 in reset, whatever d is."""
    start_clock(dut)
    await reset(dut, d=1)
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
        await ReadOnly()
        assert int(dut.q1.value) == 0 and int(dut.q2.value) == 0


@cocotb.test()
async def test_async_clear(dut):
    """rst_n clears both stages at once, between clock edges."""
    start_clock(dut)
    await reset(dut, d=1)
    await ClockCycles(dut.clk, 3)
    await ReadOnly()
    assert int(dut.q1.value) == 1 and int(dut.q2.value) == 1
    await FallingEdge(dut.clk)
    await Timer(1, unit="ns")          # mid-cycle, no rising edge before the check
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.q1.value) == 0, "q1 not cleared before the next clock edge"
    assert int(dut.q2.value) == 0, "q2 not cleared before the next clock edge"


@cocotb.test()
async def test_latency(dut):
    """An edge on d reaches q1 on the next clock edge and q2 on the one after."""
    start_clock(dut)
    await reset(dut, d=0)
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.d.value = 1
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert (int(dut.q1.value), int(dut.q2.value)) == (1, 0), "after 1 edge"
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert (int(dut.q1.value), int(dut.q2.value)) == (1, 1), "after 2 edges"


@cocotb.test()
async def test_random_stream(dut):
    """q1 follows d by one edge and q2 by two, for a random bit stream."""
    start_clock(dut)
    await reset(dut, d=0)
    rng = random.Random(2)
    prev = 0
    for n in range(500):
        await FallingEdge(dut.clk)
        bit = rng.getrandbits(1)
        dut.d.value = bit
        await RisingEdge(dut.clk)
        await ReadOnly()
        assert int(dut.q1.value) == bit, f"cycle {n}: q1"
        assert int(dut.q2.value) == prev, f"cycle {n}: q2"
        prev = bit
