"""Unit tests for profile_regs (src/profile_regs.sv).

The register layout (addresses 2 to C) is typed in from the profile-bank
table of docs/rtl-modules/register_map.md; the packed profile_t order comes
from sm_ref.PROFILE_FIELDS (docs/rtl-modules/pkg_pio_pkg.md).
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from sm_ref import PROFILE_RESET, pack_profile

# addr -> [(field, lsb in the 16-bit register, width)]
LAYOUT = {
    0x2: [("entry_pc", 0, 9)],
    0x3: [("clkdiv_int", 0, 16)],
    0x4: [("clkdiv_frac", 0, 8)],
    0x5: [("wrap_bottom", 0, 9)],
    0x6: [("autopush", 0, 1), ("autopull", 1, 1), ("in_shiftdir", 2, 1), ("out_shiftdir", 3, 1),
          ("push_thresh", 4, 5), ("pull_thresh", 9, 5), ("fjoin_tx", 14, 1), ("fjoin_rx", 15, 1)],
    0x7: [("out_base", 0, 3), ("out_count", 3, 4), ("set_base", 7, 3), ("set_count", 10, 4)],
    0x8: [("sideset_base", 0, 3), ("sideset_count", 3, 3), ("in_base", 6, 3)],
    0x9: [("side_en", 0, 1), ("side_pindir", 1, 1), ("status_sel", 2, 1), ("status_n", 3, 4),
          ("host16", 7, 1), ("jmp_pin", 8, 3)],
    0xA: [("wrap_top", 0, 9)],
    0xB: [("pages", 0, 16)],
    0xC: [("idle_pc", 0, 9)],
}


def reg_value(prof, addr):
    return sum(prof[f] << lsb for f, lsb, _ in LAYOUT.get(addr, []))


def apply_write(prof, addr, data):
    for f, lsb, w in LAYOUT.get(addr, []):
        prof[f] = (data >> lsb) & ((1 << w) - 1)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    for n in ("we", "wsel", "waddr", "wdata", "rsel", "raddr", "active_sel"):
        getattr(dut, n).value = 0
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return [dict(PROFILE_RESET) for _ in range(4)]


async def check_all(dut, model):
    for sel in range(4):
        dut.active_sel.value = sel
        dut.rsel.value = sel
        for addr in range(16):
            dut.raddr.value = addr
            await Timer(1, unit="ns")
            got = int(dut.rdata.value)
            assert got == reg_value(model[sel], addr), f"profile {sel} addr {addr:#x}: {got:#06x}"
        got = int(dut.act_cfg.value)
        assert got == pack_profile(model[sel]), f"act_cfg of profile {sel}"
    pages = sum(model[i]["pages"] << (16 * i) for i in range(4))
    entries = sum(model[i]["entry_pc"] << (9 * i) for i in range(4))
    assert int(dut.pages_of.value) == pages
    assert int(dut.entry_pc_of.value) == entries


@cocotb.test()
async def test_reset_values(dut):
    """Every profile resets to profile_reset(): CLKDIV_INT 1, PAGES 1, WRAP_TOP 511, shifts right."""
    model = await setup(dut)
    await check_all(dut, model)


@cocotb.test()
async def test_field_writes(dut):
    """Each address writes exactly its fields of the selected profile; others are untouched."""
    model = await setup(dut)
    rng = random.Random(3)
    for addr in list(LAYOUT) + [0x0, 0x1, 0xD, 0xE, 0xF]:
        for sel in range(4):
            data = rng.getrandbits(16)
            dut.we.value, dut.wsel.value, dut.waddr.value, dut.wdata.value = 1, sel, addr, data
            await FallingEdge(dut.clk)
            dut.we.value = 0
            apply_write(model[sel], addr, data)
    await check_all(dut, model)


@cocotb.test()
async def test_random_writes(dut):
    """Random writes and readback, with writes disabled half the time."""
    model = await setup(dut)
    rng = random.Random(9)
    for i in range(600):
        we = rng.random() < 0.5
        sel, addr, data = rng.randrange(4), rng.randrange(16), rng.getrandbits(16)
        dut.we.value, dut.wsel.value, dut.waddr.value, dut.wdata.value = int(we), sel, addr, data
        rs, ra, act = rng.randrange(4), rng.randrange(16), rng.randrange(4)
        dut.rsel.value, dut.raddr.value, dut.active_sel.value = rs, ra, act
        await Timer(1, unit="ns")
        assert int(dut.rdata.value) == reg_value(model[rs], ra), f"step {i}: readback"
        assert int(dut.act_cfg.value) == pack_profile(model[act]), f"step {i}: act_cfg"
        await FallingEdge(dut.clk)
        if we:
            apply_write(model[sel], addr, data)
    dut.we.value = 0
    await check_all(dut, model)
