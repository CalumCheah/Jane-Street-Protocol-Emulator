# Unit tests for pio_pkg (src/pio_pkg.sv).
#
# Layouts, reset values and constants are typed in from
# docs/rtl-modules/pkg_pio_pkg.md (fields MSB first).

import random

import cocotb
from cocotb.triggers import Timer

EXECCTRL = [("pages", 16), ("wrap_bottom", 9), ("wrap_top", 9), ("jmp_pin", 3),
            ("side_en", 1), ("side_pindir", 1), ("status_sel", 1), ("status_n", 4)]
SHIFTCTRL = [("autopush", 1), ("autopull", 1), ("push_thresh", 5), ("pull_thresh", 5),
             ("in_shiftdir", 1), ("out_shiftdir", 1), ("fjoin_tx", 1), ("fjoin_rx", 1),
             ("host16", 1)]
PINCTRL = [("out_base", 3), ("out_count", 4), ("set_base", 3), ("set_count", 4),
           ("sideset_base", 3), ("sideset_count", 3), ("in_base", 3)]
PROFILE = [("entry_pc", 9), ("clkdiv_int", 16), ("clkdiv_frac", 8),
           ("exec", EXECCTRL), ("shift", SHIFTCTRL), ("pins", PINCTRL)]
FI_CFG = [("trig_src", 1), ("target", 3), ("trigger", 3), ("edge_rising", 1), ("mode", 2),
          ("count", 16), ("delay", 16), ("width", 16)]
DEC = [("op", 3), ("reserved", 1), ("delay", 9), ("ss_valid", 1), ("ss_data", 5),
       ("ss_width", 3), ("jmp_cond", 3), ("jmp_pg", 4), ("jmp_addr", 5), ("wait_pol", 1),
       ("wait_src", 2), ("wait_idx", 5), ("sd", 3), ("bitcount", 6), ("is_pull", 1),
       ("if_flag", 1), ("block", 1), ("mov_op", 2), ("mov_src", 3), ("set_data", 13),
       ("ext_sub", 3), ("crc_bsrc", 2), ("crc_dir", 1)]

# Non-zero profile reset values; every other field resets to 0.
PROFILE_RESET = {"clkdiv_int": 1, "exec_pages": 0x0001, "exec_wrap_top": 511,
                 "shift_in_shiftdir": 1, "shift_out_shiftdir": 1}


def width(layout):
    return sum(width(w) if isinstance(w, list) else w for _, w in layout)


def flatten(layout, prefix=""):
    """[(name, lsb, width)] with nested names joined by '_'."""
    out = []
    pos = width(layout)
    for name, w in layout:
        if isinstance(w, list):
            sub = width(w)
            pos -= sub
            out += [(n, lsb + pos, ww) for n, lsb, ww in flatten(w, f"{prefix}{name}_")]
        else:
            pos -= w
            out.append((prefix + name, pos, w))
    return out


def ref_rotl8(v, b):
    return ((v << b) | (v >> (8 - b))) & 0xFF


def ref_rotr8(v, b):
    return ((v >> b) | (v << (8 - b))) & 0xFF


def ref_range_mask8(b, c):
    return sum(1 << ((b + k) % 8) for k in range(min(c, 8)))


@cocotb.test()
async def test_constants(dut):
    await Timer(1, unit="ns")  # let continuous assigns settle
    want = {"N_PINS": 8, "INSTR_W": 32, "IMEM_WORDS": 512, "PC_W": 9,
            "N_PAGES": 16, "PAGE_WORDS": 32, "N_PROFILES": 4,
            "FIFO_DEPTH": 4, "CHIP_ID": 0x5045,
            "SM_STOPPED": 0, "SM_RUNNING": 1, "SM_FAULTED": 3}
    for name, v in want.items():
        got = int(getattr(dut, f"c_{name}").value)
        assert got == v, f"{name} = {got:#x}, expected {v:#x}"


@cocotb.test()
async def test_struct_widths(dut):
    await Timer(1, unit="ns")  # let continuous assigns settle
    want = {"sm_state_e": 2, "execctrl_t": 44, "shiftctrl_t": 17, "pinctrl_t": 23,
            "profile_t": 117, "fi_cfg_t": 58, "dec_t": width(DEC)}
    # Cross-check the doc tables against the totals the doc states.
    assert width(EXECCTRL) == 44 and width(SHIFTCTRL) == 17 and width(PINCTRL) == 23
    assert width(PROFILE) == 117 and width(FI_CFG) == 58
    for name, w in want.items():
        got = int(getattr(dut, f"w_{name}").value)
        assert got == w, f"$bits({name}) = {got}, expected {w}"


async def check_layout(dut, port, layout, prefix, n=300):
    """Drive random packed words and read each field back through the struct."""
    rng = random.Random(port)
    fields = flatten(layout)
    total = width(layout)
    # Walking ones catch swapped fields of equal width; random words the rest.
    words = [1 << i for i in range(total)] + [rng.getrandbits(total) for _ in range(n)]
    for word in words:
        getattr(dut, port).value = word
        await Timer(1, unit="ns")
        for name, lsb, w in fields:
            got = int(getattr(dut, f"{prefix}{name}").value)
            want = (word >> lsb) & ((1 << w) - 1)
            assert got == want, f"{port}={word:#x}: field {name} = {got:#x}, expected {want:#x}"


@cocotb.test()
async def test_profile_layout(dut):
    await check_layout(dut, "prof_in", PROFILE, "p_")


@cocotb.test()
async def test_fi_cfg_layout(dut):
    await check_layout(dut, "fi_in", FI_CFG, "f_")


@cocotb.test()
async def test_dec_layout(dut):
    await check_layout(dut, "dec_in", DEC, "d_")


@cocotb.test()
async def test_profile_reset(dut):
    """profile_reset() packs the documented reset values into the right bits."""
    want = 0
    for name, lsb, w in flatten(PROFILE):
        want |= PROFILE_RESET.get(name, 0) << lsb
    await Timer(1, unit="ns")
    got = int(dut.prof_rst.value)
    assert got == want, f"profile_reset() = {got:#032x}, expected {want:#032x}"
    # Read back through the struct too: drive the reset word into prof_in.
    dut.prof_in.value = got
    await Timer(1, unit="ns")
    for name, _, _ in flatten(PROFILE):
        v = int(getattr(dut, f"p_{name}").value)
        assert v == PROFILE_RESET.get(name, 0), f"reset {name} = {v}"


@cocotb.test()
async def test_rotations_exhaustive(dut):
    dut.count.value = 0
    for b in range(8):
        dut.base.value = b
        for v in range(256):
            dut.v.value = v
            await Timer(1, unit="ns")
            assert int(dut.rotl.value) == ref_rotl8(v, b), f"rotl8({v:#04x}, {b})"
            assert int(dut.rotr.value) == ref_rotr8(v, b), f"rotr8({v:#04x}, {b})"
            # rotr8 undoes rotl8
            assert ref_rotr8(int(dut.rotl.value), b) == v


@cocotb.test()
async def test_range_mask8_exhaustive(dut):
    """count pins from base, modulo 8; counts 9 to 15 select all 8 pins."""
    dut.v.value = 0
    for b in range(8):
        for c in range(16):
            dut.base.value = b
            dut.count.value = c
            await Timer(1, unit="ns")
            got = int(dut.mask.value)
            assert got == ref_range_mask8(b, c), f"range_mask8({b}, {c}) = {got:08b}"
