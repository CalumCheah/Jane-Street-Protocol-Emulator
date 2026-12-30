"""Tests for programs/pioasm_x.py and programs/loader.py (pytest).

  pytest programs/

The pioasm encoder check runs when a pioasm build and a pico-examples
checkout are available:
  PIOASM=/path/to/pioasm  PICO_EXAMPLES=/path/to/pico-examples  pytest programs/
(pioasm builds from the Pico SDK: cmake -S pico-sdk/tools/pioasm -B build
-DPIOASM_VERSION_STRING=<sdk version> && make -C build). Without them those
tests are skipped. The check compares the low 16 bits of every plain program
with pioasm's words, plus wrap, origin, side-set and public symbols: an
encoder check, not a behavior claim.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "test", "unit"))
sys.path.insert(0, os.path.join(HERE, "..", "model"))
import loader  # noqa: E402
import pioasm_x as X  # noqa: E402
import sm_ref as R  # noqa: E402
from isa_legality import is_reserved  # noqa: E402

PIOASM = os.environ.get("PIOASM") or shutil.which("pioasm")
PICO_EXAMPLES = os.environ.get("PICO_EXAMPLES")
PORTED = sorted(glob.glob(os.path.join(HERE, "*.pio")))
needs_pioasm = pytest.mark.skipif(not PIOASM, reason="set PIOASM to a pioasm build")


def asm(text, **defines):
    return X.assemble(".program t\n" + text, defines)[0]


def pioasm_json(path):
    r = subprocess.run([PIOASM, "-o", "json", path], capture_output=True, text=True)
    if r.returncode:
        return None
    return {p["name"]: p for p in json.loads(r.stdout)["programs"]}


def compare(ref, ours):
    """Differences between a pioasm JSON program and ours."""
    probs = []
    words = [int(i["hex"], 16) for i in ref["instructions"]]
    if words != [w & 0xFFFF for w in ours.words]:
        probs.append(f"words {[hex(w) for w in words]} vs {[hex(w & 0xFFFF) for w in ours.words]}")
    for k, v in (("wrapTarget", ours.wrap_target), ("wrap", ours.wrap),
                 ("origin", -1 if ours.origin is None else ours.origin)):
        if ref[k] != v:
            probs.append(f"{k} {ref[k]} vs {v}")
    if ref["publicLabels"] != ours.public_labels:
        probs.append(f"public labels {ref['publicLabels']} vs {ours.public_labels}")
    if ref["publicSymbols"] != ours.public_defines:
        probs.append(f"public symbols {ref['publicSymbols']} vs {ours.public_defines}")
    ss = ref["sideset"] or {"size": 0, "optional": False, "pindirs": False}
    # pioasm's JSON size counts the enable bit of an optional side-set
    if (ss["size"], ss["optional"], ss["pindirs"]) != \
            (ours.sideset_count, ours.sideset_opt, ours.sideset_pindirs):
        probs.append(f"side-set {ss}")
    return probs


# ---------------------------------------------------------------------------
# Encoder check against pioasm
# ---------------------------------------------------------------------------
@needs_pioasm
@pytest.mark.skipif(not PICO_EXAMPLES, reason="set PICO_EXAMPLES to a pico-examples checkout")
def test_pico_examples_match_pioasm():
    """Every pico-examples program we accept encodes exactly as pioasm does;
    the ones we refuse use an instruction removed from ISA v4."""
    compared, refused = 0, []
    for path in sorted(glob.glob(os.path.join(PICO_EXAMPLES, "**", "*.pio"), recursive=True)):
        ref = pioasm_json(path)
        if ref is None:
            continue
        with open(path, encoding="utf-8") as f:
            ours = X.assemble_each(f.read(), src=path)
        for name, rp in ref.items():
            op = ours[name]
            if isinstance(op, X.AsmError):
                assert "removed in ISA v4" in op.msg or "reserved" in op.msg, op
                refused.append(name)
                continue
            assert op.plain, f"{name}: pioasm-compatible source produced XT or EXT bits"
            assert compare(rp, op) == [], f"{path}:{name}: {compare(rp, op)}"
            compared += 1
    assert compared >= 30, compared
    assert set(refused) <= {"i2c", "uart_rx", "nec_carrier_burst", "nec_carrier_control"}, refused


@needs_pioasm
@pytest.mark.parametrize("path", PORTED, ids=os.path.basename)
def test_ported_programs_match_pioasm(path, tmp_path):
    """Our ports are plain programs: pioasm assembles them to the same low
    16 bits, for every variant their .page sidecar places."""
    variants = loader.read_sidecars(path) or [loader.Placement("", path, 0)]
    for pl in variants:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for k, v in pl.defines.items():          # pioasm has no -D: edit the .define
            text, n = re.subn(rf"(\.define\s+(?:PUBLIC\s+)?{k}\s+)\S+", rf"\g<1>{v}", text)
            assert n == 1, k
        src = tmp_path / os.path.basename(path)
        src.write_text(text)
        ref = pioasm_json(str(src))
        assert ref is not None, f"pioasm refuses {path} with {pl.defines}"
        for p in X.assemble(text, src=str(src)):
            assert p.plain
            assert compare(ref[p.name], p) == [], compare(ref[p.name], p)


# ---------------------------------------------------------------------------
# Encodings, cross-checked with the independent encoders in sm_ref.py
# ---------------------------------------------------------------------------
def test_core_encodings():
    p = asm("""
        jmp x-- 0
        wait 0 pin 3
        wait 1 jmppin + 2
        in pins, 32
        out pc, 5
        push iffull noblock
        pull ifempty
        mov isr, ~null
        mov osr, ::x
        mov y, status
        set pindirs, 1
        nop
    """)
    assert p.words == [
        R.jmp(R.J_X_DEC, 0), R.wait(0, R.W_PIN, 3), R.wait(1, R.W_JMPPIN, 2),
        R.in_(R.I_PINS, 32), R.out(R.O_PC, 5), R.push(iffull=1, block=0),
        R.pull(ifempty=1), R.mov(R.M_ISR, R.MS_NULL, op=R.MOP_INV),
        R.mov(R.M_OSR, R.MS_X, op=R.MOP_REV), R.mov(R.M_Y, R.MS_STATUS),
        R.set_(R.S_PINDIRS, 1), R.mov(R.M_Y, R.MS_Y)]


def test_ext_encodings():
    p = asm("crc osr_lsb, refl\ncrc osr_msb, norm [3]\ncrc in_last, refl\ncrcld\ncrcrd\nfitrig")
    assert p.words == [R.crc(R.B_OSR_LSB, 0), R.crc(R.B_OSR_MSB, 1, dss=3),
                       R.crc(R.B_IN_LAST, 0), R.ext(R.E_CRCLD), R.ext(R.E_CRCRD),
                       R.ext(R.E_FITRIG)]
    assert not p.plain


def test_xt_set_literal_and_long_delay():
    p = asm("set x, 5000\nset y, 31\nnop [511]")
    assert p.words[0] == R.set_(R.S_X, 5000) and p.words[0] >> 24 == 5000 >> 5
    assert p.words[1] == R.set_(R.S_Y, 31) and p.words[1] >> 16 == 0
    assert p.words[2] == R.mov(R.M_Y, R.MS_Y, dss=31, dlyhi=15)
    with pytest.raises(X.AsmError, match="8191"):
        asm("set x, 8192")
    with pytest.raises(X.AsmError, match="0 to 511"):
        asm("nop [512]")


def test_sideset_and_delay_packing():
    """Delay = {DLYHI, low delay bits}, packed with no gap; 127 with 2
    side-set bits (docs/isa.md)."""
    p = X.assemble(".program t\n.side_set 1 opt\nnop side 1 [127]\nnop [3]\n")[0]
    assert p.words[0] == R.mov(R.M_Y, R.MS_Y, dss=0x10 | (1 << 3) | 7, dlyhi=15)
    assert p.words[1] == R.mov(R.M_Y, R.MS_Y, dss=3)
    assert p.sideset_count == 2
    with pytest.raises(X.AsmError, match="0 to 127"):
        X.assemble(".program t\n.side_set 1 opt\nnop [128]\n")
    with pytest.raises(X.AsmError, match="needs `side`"):
        X.assemble(".program t\n.side_set 2\nnop\n")


def test_far_jump_and_relocation():
    body = "".join("nop\n" for _ in range(40))
    p = asm("start:\n" + body + "jmp far start\njmp x-- 40\n")
    w = p.relocated(64)
    assert w[40] == R.jmp(R.J_ALWAYS, 0, pg=15)        # page 3 back to page 2
    assert w[41] == R.jmp(R.J_X_DEC, 40 + 64 - 96)      # same page, relocated
    with pytest.raises(X.AsmError, match="jmp far"):
        asm("start:\n" + body + "jmp start\n")
    q = asm("top: jmp top")
    assert q.relocated(37) == [R.jmp(R.J_ALWAYS, 5)]


@pytest.mark.parametrize("src, why", [
    ("irq 0", "irq is removed"),
    ("irq wait 0 rel", "irq is removed"),
    ("wait 1 irq 2", "IRQ is removed"),
    ("out exec, 16", "out exec"),
    ("mov exec, x", "mov exec"),
    ("in status, 1", "reserved"),
    ("mov rxfifo[0], isr", "random access"),
    ("wait 1 gpio 8", "0 to 7"),
    ("wait 1 jmppin + 4", "0 to 3"),
])
def test_removed_and_reserved_forms_refused(src, why):
    with pytest.raises(X.AsmError, match=why):
        asm(src)


def test_expressions_follow_pioasm_precedence():
    """pioasm's parser.yy binds & | ^ tightest and :: loosest; the expected
    values are what pioasm 2.2 assembles for the same lines."""
    p = asm(".define a 3\n.define b (a * 2 + 1)\nset x, (-a + 10)\nset y, (1 + 2 & 3)\n"
            "set x, b\nset y, (::1 >> 27)\n")
    assert [w & 31 | (w >> 24) << 5 for w in p.words] == [7, 3, 7, 0]


def test_defines_override():
    src = ".program t\n.define PUBLIC n 8\nset x, (n - 2)\n"
    assert X.assemble(src)[0].words[0] & 31 == 6
    p = X.assemble(src, {"n": 16})[0]
    assert p.words[0] & 31 == 14 and p.public_defines == {"n": 16}


def test_comments_and_code_blocks():
    p = X.assemble("/* block\ncomment */\n.program t ; c\n// line\nset x, 1 /* inline */\n"
                   "% c-sdk {\nint x; // set y, 2\n%}\n")[0]
    assert p.words == [R.set_(R.S_X, 1)] and p.code_blocks[0]["lang"] == "c-sdk"


# ---------------------------------------------------------------------------
# The ported programs and the image
# ---------------------------------------------------------------------------
def test_ported_programs_assemble_plain_and_legal():
    img = loader.load_programs()
    for v, pl in img.placed.items():
        assert pl.program.plain, f"{v}: ports use only pioasm-compatible instructions"
        assert not any(is_reserved(w) for w in pl.words), v
    assert all(is_reserved(img.mem[a]) for a in img.mem
               if not any(p.base <= a < p.base + p.length for p in img.placed.values())), \
        "unused words of loaded pages are reserved (fault if reached)"


def test_image_layout():
    """Word counts and page packing (build instructions step 9): I2C in page
    0; UART TX, UART RX and SPI mode 0 in page 1; the other SPI modes in
    pages 2 and 3."""
    img = loader.load_programs()
    layout = {v: (p.page, p.length) for v, p in img.placed.items()}
    assert layout == {"i2c": (0, 27), "uart_tx": (1, 4), "uart_rx": (1, 10),
                      "spi_mode0": (1, 11), "spi_mode1": (2, 11), "spi_mode2": (2, 11),
                      "spi_mode3": (3, 11)}, layout
    assert img.loaded == 0b1111
    for pl in img.placed.values():
        assert pl.pages == 1 << pl.page
        assert pl.wrap_bottom <= pl.idle_pc <= pl.wrap_top or pl.variant == "i2c"
    # routine words must not read as data records (Instr = 0)
    assert all(img["i2c"].symbols[r] % 32 for r in ("start", "stop", "rstart"))


def test_loader_relocates_shared_page():
    """Programs sharing a page get their JMP targets moved by their offset."""
    img = loader.load_programs()
    tx = img["uart_tx"]
    assert tx.base % 32 == 21
    jmp = tx.words[3]                                  # jmp x-- bitloop
    assert jmp & 0xE0E0 == 0x0040 and jmp & 31 == (tx.base + 2) % 32
