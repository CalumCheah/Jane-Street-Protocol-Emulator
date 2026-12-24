"""Unit tests for pio_unit (src/pio_unit.sv), through unit/pio_unit_tb.sv.

pio_unit is wiring only; pio_sm, the divider, FIFOs and pin latches each
have their own bench. These tests check the connections: fetch from the
SRAM at the next PC, the divider, FIFOs on both sides, pin latches and park
levels, RESTART flushing the FIFOs, and the status outputs.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

import sm_ref as R
from sm_ref import PROFILE_RESET, jmp, mov, pack_profile, pull, push, set_


class Unit:
    def __init__(self, dut):
        self.dut = dut

    async def start(self, program, **cfg):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        self.cfg = dict(PROFILE_RESET, **cfg)
        d.cfg_bits.value = pack_profile(self.cfg)
        for n in ("enable", "restart_pulse", "clear_fault_pulse", "pins_in", "txf_push",
                  "txf_wdata", "rxf_pop", "fifo_clear_tx", "fifo_clear_rx", "host_own",
                  "host_we", "host_addr", "host_wdata", "park_en", "park_val"):
            getattr(d, n).value = 0
        d.pin_en.value = 0xFF
        d.rst_n.value = 0
        await ClockCycles(d.clk, 3)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        for a in range(512):                      # every word: no X fetches
            d.host_own.value, d.host_we.value = 1, 1
            d.host_addr.value, d.host_wdata.value = a, program.get(a, 0)
            await FallingEdge(d.clk)
        d.host_own.value, d.host_we.value = 0, 0
        await FallingEdge(d.clk)

    async def go(self):
        d = self.dut
        d.enable.value, d.restart_pulse.value = 1, 1
        await FallingEdge(d.clk)
        d.restart_pulse.value = 0

    async def cycles(self, n):
        for _ in range(n):
            await FallingEdge(self.dut.clk)


def at(base, words):
    return {base + i: w for i, w in enumerate(words)}


@cocotb.test()
async def test_blink_with_divider(dut):
    """SET pins with delays at CLKDIV 2: the pin toggles every 2 x (1 + delay) system cycles."""
    u = Unit(dut)
    prog = at(0x40, [set_(R.S_PINDIRS, 1), set_(R.S_PINS, 1, dss=3), set_(R.S_PINS, 0, dss=3),
                     jmp(R.J_ALWAYS, 1)])
    await u.start(prog, entry_pc=0x40, pages=0x0004, set_base=6, set_count=1, clkdiv_int=2)
    await u.go()
    levels = []
    for _ in range(120):
        await RisingEdge(dut.clk)
        await ReadOnly()
        levels.append((int(dut.pin_out_d.value) >> 6) & 1)
        await FallingEdge(dut.clk)
    assert (int(dut.pin_dir_d.value) >> 6) & 1 == 1
    edges = [i for i in range(1, len(levels)) if levels[i] != levels[i - 1]]
    widths = [edges[i + 1] - edges[i] for i in range(len(edges) - 1)]
    assert widths[:4] == [8, 10, 8, 10], widths     # high 2x4, low 2x(4+1) for the JMP


@cocotb.test()
async def test_fifo_echo_idle(dut):
    """pull; mov isr, ~osr; push: TX words come back inverted on RX; IDLE at IDLE_PC."""
    u = Unit(dut)
    prog = at(0, [pull(), mov(R.M_ISR, R.MS_OSR, R.MOP_INV), push(), jmp(R.J_ALWAYS, 0)])
    await u.start(prog, idle_pc=0)
    await u.go()
    await u.cycles(4)
    assert int(dut.idle.value) == 1 and int(dut.stalled.value) == 1
    words = [0x12345678, 0xFFFF0000, 0x0]
    got = []
    for w in words:
        dut.txf_push.value, dut.txf_wdata.value = 1, w
        await FallingEdge(dut.clk)
        dut.txf_push.value = 0
        await u.cycles(8)
        assert int(dut.rxf_empty.value) == 0
        got.append(int(dut.rxf_rdata.value))
        dut.rxf_pop.value = 1
        await FallingEdge(dut.clk)
        dut.rxf_pop.value = 0
    assert got == [~w & 0xFFFFFFFF for w in words]
    assert int(dut.idle.value) == 1


@cocotb.test()
async def test_restart_flush_and_park(dut):
    """RESTART flushes both FIFOs and loads park levels into the pin latches."""
    u = Unit(dut)
    await u.start(at(0, [jmp(R.J_ALWAYS, 0)]))
    for w in (1, 2, 3):
        dut.txf_push.value, dut.txf_wdata.value = 1, w
        await FallingEdge(dut.clk)
    dut.txf_push.value = 0
    assert int(dut.tx_level.value) == 3
    dut.park_en.value, dut.park_val.value = 0x0F, 0x05
    dut.restart_pulse.value = 1
    await RisingEdge(dut.clk)
    await ReadOnly()
    await FallingEdge(dut.clk)
    dut.restart_pulse.value = 0
    await FallingEdge(dut.clk)
    assert int(dut.tx_level.value) == 0
    assert (int(dut.pin_dir_d.value), int(dut.pin_out_d.value)) == (0x0F, 0x05)


@cocotb.test()
async def test_page_guard_fault(dut):
    """A jump into a page outside PAGES faults with cause FAULT_PAGE and PC on that page."""
    u = Unit(dut)
    prog = at(0, [set_(R.S_X, 1), jmp(R.J_ALWAYS, 3, pg=2)])
    await u.start(prog, pages=0x0001)
    await u.go()
    await u.cycles(6)
    assert int(dut.state.value) == R.FAULTED
    assert int(dut.fault_cause.value) == R.FAULT_PAGE
    assert int(dut.pc.value) == 0x43
    assert int(dut.running.value) == 0
    dut.enable.value = 0
    dut.clear_fault_pulse.value = 1
    await FallingEdge(dut.clk)
    dut.clear_fault_pulse.value = 0
    await FallingEdge(dut.clk)
    assert int(dut.state.value) == R.STOPPED
