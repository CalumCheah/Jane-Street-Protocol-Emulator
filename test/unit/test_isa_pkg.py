# Unit tests for isa_pkg (src/isa_pkg.sv, generated from isa/instructions.json).
#
# The expected values below are typed in from docs/isa.md (v4) and
# docs/rtl-modules/pkg_isa_pkg.md, not read from the JSON, so a mistake in the
# JSON or the generator shows up here.

import random
import subprocess
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "model"))
import isa_legality  # noqa: E402  (generated legality table for the model)

JMP, WAIT, IN, OUT, PUSHPULL, MOV, EXT, SET = range(8)


def ref_is_reserved(w: int) -> bool:
    """Reserved encodings, written independently from docs/isa.md."""
    opx, pg = (w >> 24) & 0xFF, (w >> 20) & 0xF
    op = (w >> 13) & 0b111
    a = w & 0xFF
    if pg and op != JMP:                              # PG only on JMP
        return True
    if opx and op != SET:                             # OPX only on SET
        return True
    if op == EXT:
        sub, args = a >> 5, a & 0x1F
        if sub >= 0b100:
            return True
        if sub == 0b000 and a & 0b11:                 # CRC [1:0] must be 0
            return True
        if sub == 0b000 and (a >> 3) & 0b11 == 0b11:  # CRC bit source 11
            return True
        if sub in (0b001, 0b010, 0b011) and args:     # CRCLD, CRCRD, FITRIG
            return True
    if op == WAIT:
        src, idx = (a >> 5) & 0b11, a & 0x1F
        if src == 0b10:
            return True
        if src == 0b11 and idx >> 2:                  # JMPPIN idx[4:2]
            return True
        if src == 0b00 and idx >= 8:                  # GPIO index 8 to 31
            return True
        if src == 0b01 and idx >= 8:                  # PIN index 8 to 31
            return True
    if op == IN and (a >> 5) in (0b100, 0b101):
        return True
    if op == OUT and (a >> 5) == 0b111:               # was OUT EXEC
        return True
    if op == MOV and (a >> 5) == 0b100:               # was MOV EXEC
        return True
    if op == MOV and ((a >> 3) & 0b11 == 0b11 or a & 0b111 == 0b100):
        return True
    if op == SET and (a >> 5) not in (0b000, 0b001, 0b010, 0b100):
        return True
    if op == PUSHPULL and a & 0x1F:                   # [4:0] must be 0
        return True
    return False


# One legal core word per opcode, for the XT sweeps.
LEGAL_CORE = {
    JMP: 0x0000,        # jmp 0
    WAIT: 0x2020,       # wait 0 pin 0
    IN: 0x4000,         # in pins, 32
    OUT: 0x6000,        # out pins, 32
    PUSHPULL: 0x8020,   # push block
    MOV: 0xA001,        # mov pins, x
    EXT: 0xC020,        # crcld
    SET: 0xE000,        # set pins, 0
}

EXPECTED_LITERALS = {
    "OP_JMP": 0b000, "OP_WAIT": 0b001, "OP_IN": 0b010, "OP_OUT": 0b011,
    "OP_PUSHPULL": 0b100, "OP_MOV": 0b101, "OP_EXT": 0b110, "OP_SET": 0b111,
    "JMP_ALWAYS": 0b000, "JMP_NOT_X": 0b001, "JMP_X_DEC": 0b010, "JMP_NOT_Y": 0b011,
    "JMP_Y_DEC": 0b100, "JMP_X_NE_Y": 0b101, "JMP_PIN": 0b110, "JMP_NOT_OSRE": 0b111,
    "WAIT_GPIO": 0b00, "WAIT_PIN": 0b01, "WAIT_JMPPIN": 0b11,
    "IN_PINS": 0b000, "IN_X": 0b001, "IN_Y": 0b010, "IN_NULL": 0b011,
    "IN_ISR": 0b110, "IN_OSR": 0b111,
    "OUT_PINS": 0b000, "OUT_X": 0b001, "OUT_Y": 0b010, "OUT_NULL": 0b011,
    "OUT_PINDIRS": 0b100, "OUT_PC": 0b101, "OUT_ISR": 0b110,
    "MOV_DST_PINS": 0b000, "MOV_DST_X": 0b001, "MOV_DST_Y": 0b010, "MOV_DST_PINDIRS": 0b011,
    "MOV_DST_PC": 0b101, "MOV_DST_ISR": 0b110, "MOV_DST_OSR": 0b111,
    "MOV_OP_NONE": 0b00, "MOV_OP_INVERT": 0b01, "MOV_OP_REVERSE": 0b10,
    "MOV_SRC_PINS": 0b000, "MOV_SRC_X": 0b001, "MOV_SRC_Y": 0b010, "MOV_SRC_NULL": 0b011,
    "MOV_SRC_STATUS": 0b101, "MOV_SRC_ISR": 0b110, "MOV_SRC_OSR": 0b111,
    "EXT_CRC": 0b000, "EXT_CRCLD": 0b001, "EXT_CRCRD": 0b010, "EXT_FITRIG": 0b011,
    "BSRC_OSR_LSB": 0b00, "BSRC_OSR_MSB": 0b01, "BSRC_IN_LAST": 0b10,
    "SET_PINS": 0b000, "SET_X": 0b001, "SET_Y": 0b010, "SET_PINDIRS": 0b100,
}

# output port -> (hi, lo)
FIELDS = {
    "opx": (31, 24), "pg": (23, 20), "dlyhi": (19, 16),
    "op": (15, 13), "dss": (12, 8), "arg": (7, 0),
    "jmp_cond": (7, 5), "jmp_addr": (4, 0),
    "wait_pol": (7, 7), "wait_src": (6, 5), "wait_idx": (4, 0),
    "in_src": (7, 5), "in_count": (4, 0),
    "out_dst": (7, 5), "out_count": (4, 0),
    "pp_is_pull": (7, 7), "pp_if_flag": (6, 6), "pp_block": (5, 5), "pp_zero": (4, 0),
    "mov_dst": (7, 5), "mov_op": (4, 3), "mov_src": (2, 0),
    "ext_sub": (7, 5), "ext_bsrc": (4, 3), "ext_dir": (2, 2), "ext_crc_zero": (1, 0),
    "ext_args": (4, 0),
    "set_dst": (7, 5), "set_data": (4, 0),
}


def bits(w, hi, lo):
    return (w >> lo) & ((1 << (hi - lo + 1)) - 1)


def xt_sweep_words():
    """Every value of each XT field, alone, on a legal core word of each opcode."""
    words = []
    for core in LEGAL_CORE.values():
        words += [core | (v << 24) for v in range(256)]          # OPX
        words += [core | (v << 20) for v in range(1, 16)]        # PG
        words += [core | (v << 16) for v in range(1, 16)]        # DLYHI
    return words


def random_words(n, seed):
    """Random 32-bit words; XT fields are often 0 so core rules get exercised."""
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        opx = rng.getrandbits(8) if rng.random() < 0.3 else 0
        pg = rng.getrandbits(4) if rng.random() < 0.3 else 0
        out.append((opx << 24) | (pg << 20) | rng.getrandbits(20))
    return out


@cocotb.test()
async def test_generated_files_current(dut):
    """src/isa_pkg.sv and model/isa_legality.py match isa/instructions.json."""
    r = subprocess.run([sys.executable, str(ROOT / "isa" / "gen_isa.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@cocotb.test()
async def test_literals(dut):
    """Every opcode and enum literal has the value given in the docs."""
    await Timer(1, unit="ns")  # let continuous assigns settle
    for name, want in EXPECTED_LITERALS.items():
        got = int(getattr(dut, f"k_{name}").value)
        assert got == want, f"{name} = {got:b}, expected {want:b}"


@cocotb.test()
async def test_model_table_matches_reference(dut):
    """The generated model table agrees with the reference: every core word
    with XT = 0, the XT sweeps, and random words."""
    words = list(range(1 << 16)) + xt_sweep_words() + random_words(50000, 7)
    bad = [w for w in words if isa_legality.is_reserved(w) != ref_is_reserved(w)]
    assert not bad, f"{len(bad)} words differ, first 0x{bad[0]:08X}"


async def check_rtl(dut, words):
    mismatches = []
    n_reserved = 0
    for w in words:
        dut.instr.value = w
        await Timer(1, unit="ns")
        want = ref_is_reserved(w)
        n_reserved += want
        if int(dut.reserved.value) != want:
            mismatches.append(w)
    assert not mismatches, (
        f"{len(mismatches)} mismatches, first 0x{mismatches[0]:08X} "
        f"(reserved should be {int(ref_is_reserved(mismatches[0]))})")
    return n_reserved


@cocotb.test()
async def test_is_reserved_core_exhaustive(dut):
    """RTL is_reserved agrees with the reference on all 65,536 core words, XT = 0."""
    n = await check_rtl(dut, range(1 << 16))
    dut._log.info(f"{n} of 65536 core words reserved")


@cocotb.test()
async def test_is_reserved_xt(dut):
    """XT rules: PG only on JMP, OPX only on SET, DLYHI on every opcode."""
    await check_rtl(dut, xt_sweep_words())


@cocotb.test()
async def test_is_reserved_random(dut):
    await check_rtl(dut, random_words(20000, 11))


@cocotb.test()
async def test_reserved_examples(dut):
    """Hand-picked words on both sides of each reserved boundary."""
    cases = [
        (0x00000000, False, "jmp 0"),
        (0x00F00000, False, "jmp far, PG 15"),
        (0x00F0E000, True, "set with PG 15"),
        (0xFF00E000, False, "set pins with OPX FF"),
        (0x01000000, True, "jmp with OPX 1"),
        (0x01002020, True, "wait with OPX 1"),
        (0x000FA001, False, "mov with DLYHI 15"),
        (0x0000C000, False, "crc osr_lsb, refl"),
        (0x0000C014, False, "crc in_last, norm"),
        (0x0000C01C, True, "crc bit source 11"),
        (0x0000C001, True, "crc with bit 0 set"),
        (0x0000C020, False, "crcld"),
        (0x0000C021, True, "crcld with bit 0 set"),
        (0x0000C040, False, "crcrd"),
        (0x0000C060, False, "fitrig"),
        (0x0000C070, True, "fitrig with bit 4 set"),
        (0x0000C080, True, "ext sub 100"),
        (0x0000C0E0, True, "ext sub 111"),
        (0x00002007, False, "wait 0 gpio 7"),
        (0x00002008, True, "wait 0 gpio 8"),
        (0x00002027, False, "wait 0 pin 7"),
        (0x00002028, True, "wait 0 pin 8"),
        (0x0000203F, True, "wait 0 pin 31"),
        (0x00002040, True, "wait src 10"),
        (0x000020E3, False, "wait 1 jmppin + 3"),
        (0x00002064, True, "wait jmppin idx 4"),
        (0x000060C0, False, "out isr, 32"),
        (0x000060E0, True, "out dst 111 (was exec)"),
        (0x0000A0A1, False, "mov pc, x"),
        (0x0000A081, True, "mov dst 100 (was exec)"),
        (0x00004080, True, "in src 100"),
        (0x000040A0, True, "in src 101"),
        (0x00008020, False, "push block"),
        (0x000080A0, False, "pull block"),
        (0x00008090, True, "mov rxfifo form (bit 4 set)"),
        (0x0000A062, False, "mov pindirs, y"),
        (0x0000A01A, True, "mov op 11"),
        (0x0000A024, True, "mov src 100"),
        (0x0000E081, False, "set pindirs, 1"),
        (0x0000E061, True, "set dst 011"),
    ]
    for w, want, what in cases:
        assert ref_is_reserved(w) == want, f"reference disagrees on 0x{w:08X} ({what})"
        dut.instr.value = w
        await Timer(1, unit="ns")
        assert int(dut.reserved.value) == want, f"0x{w:08X} ({what}): reserved should be {want}"


@cocotb.test()
async def test_field_functions(dut):
    """Every field function returns the documented bit slice."""
    rng = random.Random(0x1503)
    words = [0x00000000, 0xFFFFFFFF, 0xAAAAAAAA, 0x55555555] + \
        [rng.getrandbits(32) for _ in range(2000)]
    for w in words:
        dut.instr.value = w
        await Timer(1, unit="ns")
        for port, (hi, lo) in FIELDS.items():
            got = int(getattr(dut, port).value)
            assert got == bits(w, hi, lo), \
                f"0x{w:08X}: {port} = {got:#x}, expected {bits(w, hi, lo):#x}"
