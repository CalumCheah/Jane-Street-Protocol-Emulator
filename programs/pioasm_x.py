#!/usr/bin/env python3
"""pioasm_x: assembler for the PIO-inspired protocol engine, ISA v4.

Accepts pioasm syntax (Raspberry Pi Pico SDK) plus our extensions from
docs/isa.md, and emits fixed 32-bit words: the borrowed 16-bit core in
[15:0] and the XT half (OPX, PG, DLYHI) in [31:16].

Extensions
  jmp [cond,] far <target>   jump into another page: PG = target page - this page
  [d] beyond the PIO limit   long delay; the high bits go to DLYHI, so the
                             limit is 2^(delay bits + 4) - 1 (511 without side-set)
  set <dst>, 0 to 8191       13-bit literal; the high bits go to OPX
  crc <osr_lsb|osr_msb|in_last>, <refl|norm>
  crcld, crcrd, fitrig       EXT sub-ops (opcode 110)

Removed from the ISA, refused with an error naming the replacement: irq,
wait irq, out exec, mov exec, in status, mov rxfifo[], .fifo txput/txget/
putget and .mov_status irq.

Addresses are program-relative, as in pioasm. Program.relocated(base)
re-encodes every JMP for a load address, which is what programs/loader.py
does; a plain JMP whose target lands in another page is an error there (use
`jmp far`).

The low 16 bits of a plain program (no XT bits, no EXT) equal pioasm's
output; programs/test_pioasm_x.py checks that against a pioasm build. That
is an encoder check, not a claim that programs behave as on the RP2350.

Usage
  pioasm_x.py prog.pio                  listing: address, word, source
  pioasm_x.py -o json prog.pio [out]    pioasm-style JSON, 8-digit hex words
  pioasm_x.py -o hex prog.pio [out]     one 8-digit word per line (one program)
  pioasm_x.py -D NAME=VALUE ...         set a .define (overrides the source)
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field

REMOVED = "removed in ISA v4 (docs/isa.md)"
MAX_WORDS = 512


class AsmError(Exception):
    def __init__(self, msg, line=None, src=None):
        self.msg, self.line, self.src = msg, line, src
        where = f"{src or '<input>'}:{line}: " if line else (f"{src}: " if src else "")
        super().__init__(where + msg)


# ---------------------------------------------------------------------------
# Encoding tables (docs/isa.md, "Encoding")
# ---------------------------------------------------------------------------
OP_JMP, OP_WAIT, OP_IN, OP_OUT, OP_PUSHPULL, OP_MOV, OP_EXT, OP_SET = range(8)

JMP_COND = {"": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!osre": 7}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "isr": 6, "osr": 7}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "pc": 5, "isr": 6, "osr": 7}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 5, "isr": 6, "osr": 7}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}
CRC_BSRC = {"osr_lsb": 0, "osr_msb": 1, "in_last": 2}
CRC_DIR = {"refl": 0, "norm": 1}
EXT_SUB = {"crc": 0, "crcld": 1, "crcrd": 2, "fitrig": 3}
WAIT_SRC = ("gpio", "pin", "irq", "jmppin")
SIDE_WORDS = ("side", "sideset", "side_set")

# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------
_TOK = re.compile(r"""
    (?P<ws>\s+)
  | (?P<float>\d*\.\d+)
  | (?P<num>0[xX][0-9a-fA-F]+|0[bB][01]+|\d+)
  | (?P<dir>\.[A-Za-z_][A-Za-z0-9_]*)
  | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>::|--|!=|<<|>>|[,:\[\]()+\-*/|&^!~<=])
""", re.X)


@dataclass
class Tok:
    kind: str     # num, float, dir, id, op
    text: str

    @property
    def low(self):
        return self.text.lower()


def _tokenize(s, line, src):
    toks, i = [], 0
    while i < len(s):
        m = _TOK.match(s, i)
        if not m:
            raise AsmError(f"unexpected character {s[i]!r}", line, src)
        i = m.end()
        if m.lastgroup != "ws":
            toks.append(Tok(m.lastgroup, m.group()))
    return toks


_BLOCK_START = re.compile(r"^\s*%\s*([A-Za-z0-9_-]*)\s*\{\s*$")


def _logical_lines(text, src):
    """Yield (line number, code) with comments removed, and
    ('block', lang, contents) entries for % lang { ... %} code blocks."""
    in_comment = False
    block = None
    for n, raw in enumerate(text.splitlines(), 1):
        if block is not None:
            if raw.strip().startswith("%}"):
                yield n, ("block", block[0], "\n".join(block[1]) + "\n")
                block = None
            else:
                block[1].append(raw)
            continue
        if not in_comment:
            m = _BLOCK_START.match(raw)
            if m:
                block = (m.group(1) or "c-sdk", [])
                continue
        out, i = [], 0
        while i < len(raw):
            if in_comment:
                j = raw.find("*/", i)
                if j < 0:
                    i = len(raw)
                    break
                in_comment, i = False, j + 2
                continue
            if raw[i] == ";" or raw.startswith("//", i):
                break
            if raw.startswith("/*", i):
                in_comment, i = True, i + 2
                continue
            out.append(raw[i])
            i += 1
        code = "".join(out).strip()
        if code:
            yield n, code
    if block is not None:
        raise AsmError("code block not closed with %}", None, src)


# ---------------------------------------------------------------------------
# Expressions (pioasm grammar: `value` is INT, ID or (expression))
# ---------------------------------------------------------------------------
# Binding strength, as declared in pioasm's parser.yy (later = tighter).
_BINARY = {"<<": 2, ">>": 2, "+": 3, "-": 3, "*": 4, "/": 4, "&": 5, "|": 5, "^": 5}


def _num(text):
    t = text.lower()
    if t.startswith("0x"):
        return int(t, 16)
    if t.startswith("0b"):
        return int(t[2:], 2)
    return int(t, 10)


def _rev32(v):
    return int(f"{v & 0xFFFFFFFF:032b}"[::-1], 2)


def _cdiv(a, b):
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


class _Cursor:
    def __init__(self, toks, line, src):
        self.t, self.i, self.line, self.src = toks, 0, line, src

    def err(self, msg):
        raise AsmError(msg, self.line, self.src)

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def at_end(self):
        return self.i >= len(self.t)

    def next(self):
        tok = self.peek()
        if tok is None:
            self.err("unexpected end of line")
        self.i += 1
        return tok

    def is_op(self, text, k=0):
        tok = self.peek(k)
        return tok is not None and tok.kind == "op" and tok.text == text

    def is_word(self, *words, k=0):
        tok = self.peek(k)
        return tok is not None and tok.kind == "id" and tok.low in words

    def take_op(self, text):
        if self.is_op(text):
            self.i += 1
            return True
        return False

    def take_word(self, *words):
        if self.is_word(*words):
            return self.next().low
        return None

    def comma(self):
        self.take_op(",")

    def expect_word(self, table, what):
        tok = self.next()
        if tok.kind != "id" or tok.low not in table:
            self.err(f"expected {what}, got {tok.text!r}")
        return tok.low

    # value: INT | ID | ( expression )
    def value(self):
        tok = self.next()
        if tok.kind == "num":
            return ("int", _num(tok.text))
        if tok.kind == "id":
            return ("sym", tok.text, self.line)
        if tok.kind == "op" and tok.text == "(":
            e = self.expr()
            if not self.take_op(")"):
                self.err("expected )")
            return e
        self.err(f"expected a value, got {tok.text!r}")

    def expr(self, min_prec=1):
        # A prefix operator takes the precedence of its token (bison %prec
        # rules): -a+b is (-a)+b, -a*b is -(a*b), ::a+b is ::(a+b).
        if self.take_op("-"):
            lhs = ("neg", self.expr(_BINARY["-"] + 1))
        elif self.take_op("::"):
            lhs = ("rev", self.expr(2))
        else:
            lhs = self.value()
        while True:
            tok = self.peek()
            if tok is None or tok.kind != "op" or tok.text not in _BINARY:
                return lhs
            prec = _BINARY[tok.text]
            if prec < min_prec:
                return lhs
            self.i += 1
            rhs = self.expr(prec + 1)
            lhs = ("bin", tok.text, lhs, rhs)


# ---------------------------------------------------------------------------
# Program
# ---------------------------------------------------------------------------
@dataclass
class Program:
    """One assembled program. `words` are encoded for load address
    `origin` (0 if the program has no .origin); use relocated() for others."""
    name: str
    words: list
    texts: list
    lines: list
    wrap_target: int
    wrap: int
    origin: object = None
    sideset_size: int = 0          # side-set data bits, not counting the enable bit
    sideset_opt: bool = False
    sideset_pindirs: bool = False
    labels: dict = field(default_factory=dict)
    public_labels: dict = field(default_factory=dict)
    defines: dict = field(default_factory=dict)
    public_defines: dict = field(default_factory=dict)
    jmp_targets: dict = field(default_factory=dict)   # index -> (target index, far)
    hints: dict = field(default_factory=dict)          # .in .out .set .fifo .mov_status .clock_div
    pio_version: int = 0
    code_blocks: list = field(default_factory=list)
    src: str = None

    @property
    def sideset_count(self):
        """SIDESET_COUNT for the profile: data bits plus the enable bit."""
        return self.sideset_size + int(self.sideset_opt)

    @property
    def plain(self):
        """No XT bits and no EXT: the core half is a pioasm-compatible word."""
        return all(w >> 16 == 0 and (w >> 13) & 7 != OP_EXT for w in self.words)

    def relocated(self, base):
        """The words for load address `base` (absolute, 0 to 511)."""
        if base < 0 or base + len(self.words) > MAX_WORDS:
            raise AsmError(f"program {self.name} ({len(self.words)} words) does not fit at {base}",
                           src=self.src)
        words = list(self.words)
        for s, (t, far) in self.jmp_targets.items():
            words[s] = _encode_jmp_target(words[s], base + s, base + t, far,
                                          self.lines[s], self.src, self.name)
        return words


def _encode_jmp_target(word, src_abs, tgt_abs, far, line, src, name):
    if not 0 <= tgt_abs < MAX_WORDS:
        raise AsmError(f"{name}: jump target {tgt_abs} is outside the instruction memory", line, src)
    pg = ((tgt_abs >> 5) - (src_abs >> 5)) & 15
    if pg and not far:
        raise AsmError(f"{name}: jump target {tgt_abs} is in another page than the jump "
                       f"({src_abs}); use `jmp far`", line, src)
    return (word & ~((0xF << 20) | 0x1F)) | (pg << 20) | (tgt_abs & 31)


class _Draft:
    def __init__(self, name, line):
        self.name, self.line = name, line
        self.items = []            # parsed instructions
        self.labels, self.public = {}, set()
        self.defines, self.public_defines = {}, set()
        self.sideset = None        # (size expr, opt, pindirs, line)
        self.origin = None
        self.wrap_target = self.wrap = None
        self.hints = {}
        self.pio_version = None
        self.code_blocks = []


# ---------------------------------------------------------------------------
# Assembler
# ---------------------------------------------------------------------------
class Assembler:
    def __init__(self, defines=None, src=None):
        self.src = src
        self.overrides = dict(defines or {})
        self.global_defines = {k: ("int", v) for k, v in self.overrides.items()}
        self.global_public = set()
        self.global_code_blocks = []
        self.pio_version = 0
        self.progs = []

    # -- parsing --
    def parse(self, text):
        for n, code in _logical_lines(text, self.src):
            if isinstance(code, tuple):
                (self.progs[-1].code_blocks if self.progs else self.global_code_blocks).append(
                    {"lang": code[1], "contents": code[2]})
                continue
            self._line(_Cursor(_tokenize(code, n, self.src), n, self.src), code)

    def _prog(self, cur, what):
        if not self.progs:
            cur.err(f"{what} before .program")
        return self.progs[-1]

    def _line(self, cur, code):
        tok = cur.peek()
        if tok.kind == "dir":
            self._directive(cur)
            return
        # label declaration: [public|*] name ':'
        public = False
        if (cur.is_word("public") or cur.is_op("*")) and cur.peek(1) is not None \
                and cur.peek(1).kind == "id" and cur.is_op(":", 2):
            cur.next()
            public = True
        if cur.peek() is not None and cur.peek().kind == "id" and cur.is_op(":", 1):
            name = cur.next().text
            cur.next()
            p = self._prog(cur, "label")
            if name in p.labels or name in p.defines:
                cur.err(f"symbol {name} already defined")
            p.labels[name] = len(p.items)
            if public:
                p.public.add(name)
            if cur.at_end():
                return
            code = code.split(":", 1)[1].strip()
        p = self._prog(cur, "instruction")
        item = self._instruction(cur)
        item["line"], item["text"] = cur.line, code
        p.items.append(item)

    def _directive(self, cur):
        d = cur.next().low
        if d == ".program":
            name = cur.next()
            if name.kind != "id":
                cur.err("expected a program name")
            if any(p.name == name.text for p in self.progs):
                cur.err(f"program {name.text} already exists")
            self.progs.append(_Draft(name.text, cur.line))
        elif d == ".define":
            public = bool(cur.take_word("public") or cur.take_op("*"))
            name = cur.next()
            if name.kind != "id":
                cur.err("expected a symbol name after .define")
            e = cur.expr()
            if name.text in self.overrides:
                e = ("int", self.overrides[name.text])
            if self.progs:
                p = self.progs[-1]
                if name.text in p.labels or name.text in p.defines:
                    cur.err(f"symbol {name.text} already defined")
                p.defines[name.text] = e
                if public:
                    p.public_defines.add(name.text)
            else:
                if name.text in self.global_defines and name.text not in self.overrides:
                    cur.err(f"symbol {name.text} already defined")
                self.global_defines[name.text] = e
                if public:
                    self.global_public.add(name.text)
        elif d == ".origin":
            self._prog(cur, ".origin").origin = (cur.value(), cur.line)
        elif d == ".pio_version":
            tok = cur.next()
            v = {"rp2040": 0, "rp2350": 1}.get(tok.low) if tok.kind == "id" else _num(tok.text)
            if v not in (0, 1):
                cur.err("expected .pio_version 0, 1, RP2040 or RP2350")
            if self.progs:
                self.progs[-1].pio_version = v
            else:
                self.pio_version = v
        elif d == ".side_set":
            p = self._prog(cur, ".side_set")
            size = cur.value()
            opt = bool(cur.take_word("opt", "optional"))
            pindirs = bool(cur.take_word("pindirs"))
            p.sideset = (size, opt, pindirs, cur.line)
        elif d == ".wrap_target":
            self._prog(cur, ".wrap_target").wrap_target = len(self.progs[-1].items)
        elif d == ".wrap":
            p = self._prog(cur, ".wrap")
            if not p.items:
                cur.err(".wrap with no instructions before it")
            p.wrap = len(p.items) - 1
        elif d == ".word":
            p = self._prog(cur, ".word")
            p.items.append({"kind": "word", "value": cur.value(), "line": cur.line,
                            "text": ".word"})
        elif d == ".lang_opt":
            cur.i = len(cur.t)            # language options do not affect the words
        elif d in (".in", ".out"):
            p = self._prog(cur, d)
            count = cur.value()
            right = cur.take_word("left", "right")
            auto = cur.take_word("auto", "manual")
            thresh = None if cur.at_end() else cur.value()
            p.hints[d[1:]] = {"count": count, "right": right != "left",
                              "auto": auto == "auto", "threshold": thresh}
        elif d == ".set":
            self._prog(cur, d).hints["set"] = {"count": cur.value()}
        elif d == ".fifo":
            p = self._prog(cur, d)
            mode = cur.next().low
            if mode in ("txput", "txget", "putget"):
                cur.err(f".fifo {mode}: RX FIFO random access is {REMOVED}")
            if mode not in ("txrx", "tx", "rx"):
                cur.err("expected .fifo txrx, tx or rx")
            p.hints["fifo"] = mode
        elif d == ".mov_status":
            p = self._prog(cur, d)
            which = cur.next().low
            if which == "irq":
                cur.err(f".mov_status irq: IRQ is {REMOVED}")
            if which not in ("txfifo", "rxfifo") or not cur.take_op("<"):
                cur.err("expected .mov_status txfifo < N or rxfifo < N")
            p.hints["mov_status"] = {"sel": which, "n": cur.value()}
        elif d == ".clock_div":
            tok = cur.next()
            self._prog(cur, d).hints["clock_div"] = float(tok.text)
        else:
            cur.err(f"unknown directive {d}")
        if not cur.at_end():
            cur.err(f"unexpected {cur.peek().text!r} after {d}")

    def _instruction(self, cur):
        tok = cur.next()
        if tok.kind != "id":
            cur.err(f"expected an instruction, got {tok.text!r}")
        m = tok.low
        it = {"kind": m}
        if m == "nop":
            pass
        elif m == "jmp":
            cond = ""
            if cur.is_op("!") and cur.is_word("x", "y", "osre", k=1):
                cur.next()
                cond = "!" + cur.next().low
            elif cur.is_word("x") and cur.is_op("!=", 1) and cur.is_word("y", k=2):
                cur.i += 3
                cond = "x!=y"
            elif cur.is_word("x", "y") and cur.is_op("--", 1):
                cond = cur.next().low + "--"
                cur.next()
            elif cur.is_word("pin") and cur.peek(1) is not None:
                cur.next()
                cond = "pin"
            cur.comma()
            it["far"] = bool(cur.take_word("far"))
            it["cond"], it["target"] = cond, cur.expr()
        elif m == "wait":
            it["pol"] = ("int", 1) if cur.is_word(*WAIT_SRC) else cur.value()
            src = cur.expect_word(WAIT_SRC, "gpio, pin or jmppin")
            if src == "irq":
                cur.err(f"wait irq: IRQ is {REMOVED}; wait on a pin, or poll the RX FIFO")
            it["src"] = src
            if src == "jmppin":
                it["idx"] = cur.value() if cur.take_op("+") else ("int", 0)
            else:
                cur.comma()
                it["idx"] = cur.value()
        elif m == "in":
            if cur.is_word("status"):
                cur.err("in status is reserved in ISA v4 (IN src 101); use mov <dst>, status")
            it["src"] = cur.expect_word(IN_SRC, "an IN source")
            cur.comma()
            it["count"] = cur.value()
        elif m == "out":
            if cur.is_word("exec"):
                cur.err(f"out exec is {REMOVED}; dispatch to fixed routines with `out pc` "
                        "or `mov pc` instead")
            it["dst"] = cur.expect_word(OUT_DST, "an OUT destination")
            cur.comma()
            it["count"] = cur.value()
        elif m in ("push", "pull"):
            it["if"] = bool(cur.take_word("iffull" if m == "push" else "ifempty"))
            b = cur.take_word("block", "noblock")
            it["block"] = b != "noblock"
        elif m == "mov":
            if cur.is_word("exec"):
                cur.err(f"mov exec is {REMOVED}; dispatch to fixed routines with `mov pc` instead")
            if cur.is_word("rxfifo"):
                cur.err(f"mov rxfifo[]: RX FIFO random access is {REMOVED}")
            it["dst"] = cur.expect_word(MOV_DST, "a MOV destination")
            cur.comma()
            op = 0
            if cur.take_op("!") or cur.take_op("~"):
                op = 1
            elif cur.take_op("::"):
                op = 2
            if cur.is_word("rxfifo"):
                cur.err(f"mov rxfifo[]: RX FIFO random access is {REMOVED}")
            it["op"], it["src"] = op, cur.expect_word(MOV_SRC, "a MOV source")
        elif m == "irq":
            cur.err(f"irq is {REMOVED}; with one SM there is nothing to signal. Replace it, "
                    "for example with a PUSH of a flagged word the host can recognise")
        elif m == "set":
            it["dst"] = cur.expect_word(SET_DST, "a SET destination")
            cur.comma()
            it["value"] = cur.value()
        elif m == "crc":
            it["bsrc"] = cur.expect_word(CRC_BSRC, "a CRC bit source (osr_lsb, osr_msb, in_last)")
            cur.comma()
            it["dir"] = cur.expect_word(CRC_DIR, "a CRC direction (refl or norm)")
        elif m in ("crcld", "crcrd", "fitrig"):
            pass
        else:
            cur.err(f"unknown instruction {tok.text!r}")
        # side-set and delay, in either order
        it["side"] = it["delay"] = None
        while not cur.at_end():
            if cur.take_word(*SIDE_WORDS):
                if it["side"] is not None:
                    cur.err("side-set given twice")
                it["side"] = cur.value()
            elif cur.take_op("["):
                if it["delay"] is not None:
                    cur.err("delay given twice")
                it["delay"] = cur.expr()
                if not cur.take_op("]"):
                    cur.err("expected ]")
            else:
                cur.err(f"unexpected {cur.peek().text!r}")
        return it

    # -- resolution and encoding --
    def _resolver(self, p):
        cache, busy = {}, set()

        def look(name, line):
            if name in p.labels:
                return p.labels[name]
            if name in cache:
                return cache[name]
            e = p.defines.get(name, self.global_defines.get(name))
            if e is None:
                raise AsmError(f"undefined symbol {name}", line, self.src)
            if name in busy:
                raise AsmError(f"symbol {name} is defined in terms of itself", line, self.src)
            busy.add(name)
            cache[name] = ev(e)
            busy.discard(name)
            return cache[name]

        def ev(e):
            k = e[0]
            if k == "int":
                return e[1]
            if k == "sym":
                return look(e[1], e[2])
            if k == "neg":
                return -ev(e[1])
            if k == "rev":
                return _rev32(ev(e[1]))
            a, b = ev(e[2]), ev(e[3])
            o = e[1]
            if o == "/":
                if b == 0:
                    raise AsmError("division by zero", None, self.src)
                return _cdiv(a, b)
            return {"+": a + b, "-": a - b, "*": a * b, "&": a & b, "|": a | b, "^": a ^ b,
                    "<<": a << b, ">>": a >> b}[o]

        return ev, look

    def build(self):
        out = []
        for p in self.progs:
            out.append(self._build(p))
        return out

    def _build(self, p):
        ev, look = self._resolver(p)

        def err(msg, line):
            raise AsmError(f"{p.name}: {msg}", line, self.src)

        size, opt, pindirs = 0, False, False
        if p.sideset is not None:
            size, opt, pindirs = ev(p.sideset[0]), p.sideset[1], p.sideset[2]
            if size < 0 or size > (4 if opt else 5):
                err(f"side-set count {size}{' opt' if opt else ''} does not fit the 5-bit field",
                    p.sideset[3])
        ss_bits = size + int(opt) if size else 0
        dly_bits = 5 - ss_bits
        delay_max = (1 << (dly_bits + 4)) - 1

        if not p.items:
            err("program has no instructions", p.line)
        if len(p.items) > MAX_WORDS:
            err(f"{len(p.items)} instructions do not fit {MAX_WORDS} words", p.line)
        origin = None
        if p.origin is not None:
            origin = ev(p.origin[0])
            if not 0 <= origin < MAX_WORDS:
                err(f".origin {origin} is outside the instruction memory", p.origin[1])
        base = origin or 0

        words, jmps = [], {}
        for s, it in enumerate(p.items):
            line = it["line"]
            if it["kind"] == "word":
                w = ev(it["value"])
                if not 0 <= w <= 0xFFFFFFFF:
                    err(".word value does not fit 32 bits", line)
                words.append(w)
                continue
            core, xt_opx, target = self._core(it, ev, err, line)
            # side-set / delay field
            dss = 0
            if it["side"] is not None:
                if not size:
                    err("side-set given but the program has no .side_set", line)
                v = ev(it["side"])
                if not 0 <= v < (1 << size):
                    err(f"side-set value {v} does not fit {size} bit(s)", line)
                dss = (v << (5 - ss_bits)) | (0x10 if opt else 0)
            elif size and not opt:
                err("instruction needs `side`: the program's .side_set is not optional", line)
            d = ev(it["delay"]) if it["delay"] is not None else 0
            if not 0 <= d <= delay_max:
                err(f"delay {d} is out of range (0 to {delay_max} with "
                    f"{ss_bits} side-set bit(s))", line)
            dss |= d & ((1 << dly_bits) - 1)
            dlyhi = d >> dly_bits
            w = (xt_opx << 24) | (dlyhi << 16) | core | (dss << 8)
            if target is not None:
                jmps[s] = (target, it["far"])
            words.append(w)

        for s, (t, far) in jmps.items():
            if not 0 <= t < len(p.items) and not far:
                # pioasm allows any 5-bit target; we keep targets inside the program
                err(f"jump target {t} is outside the program", p.items[s]["line"])
            words[s] = _encode_jmp_target(words[s], base + s, base + t, far,
                                          p.items[s]["line"], self.src, p.name)

        wrap_target = p.wrap_target if p.wrap_target is not None else 0
        wrap = p.wrap if p.wrap is not None else len(words) - 1
        if wrap_target >= len(words):
            err(".wrap_target after the last instruction", p.line)
        defines = {}
        for k in {**self.global_defines, **p.defines}:
            try:
                defines[k] = look(k, None)
            except AsmError:
                if k in p.public_defines or k in self.global_public:
                    raise
        for k in p.public_defines:
            if k not in defines:
                err(f"public symbol {k} cannot be resolved", p.line)
        hints = {}
        for k, h in p.hints.items():
            if isinstance(h, dict):
                hints[k] = {f: (ev(v) if isinstance(v, tuple) else v) for f, v in h.items()}
            else:
                hints[k] = h
        return Program(
            name=p.name, words=words, texts=[it["text"] for it in p.items],
            lines=[it["line"] for it in p.items], wrap_target=wrap_target, wrap=wrap,
            origin=origin, sideset_size=size, sideset_opt=opt, sideset_pindirs=pindirs,
            labels=dict(p.labels), public_labels={k: p.labels[k] for k in sorted(p.public)},
            defines=defines,
            public_defines={k: defines[k] for k in sorted(p.public_defines)},
            jmp_targets=jmps, hints=hints,
            pio_version=p.pio_version if p.pio_version is not None else self.pio_version,
            code_blocks=p.code_blocks, src=self.src)

    def _core(self, it, ev, err, line):
        """(core bits except delay/side-set, OPX, jump target or None)."""
        k = it["kind"]

        def count(e):
            n = ev(e)
            if not 1 <= n <= 32:
                err(f"bit count {n} must be 1 to 32", line)
            return n & 31

        if k == "nop":
            return (OP_MOV << 13) | (MOV_DST["y"] << 5) | MOV_SRC["y"], 0, None
        if k == "jmp":
            t = ev(it["target"])
            return (OP_JMP << 13) | (JMP_COND[it["cond"]] << 5), 0, t
        if k == "wait":
            pol = ev(it["pol"])
            if pol not in (0, 1):
                err("wait polarity must be 0 or 1", line)
            idx = ev(it["idx"])
            if it["src"] == "jmppin":
                if not 0 <= idx <= 3:
                    err("wait jmppin offset must be 0 to 3", line)
                src = 3
            else:
                if not 0 <= idx <= 7:
                    err(f"wait {it['src']} index {idx}: only pins 0 to 7 exist "
                        "(8 to 31 are reserved)", line)
                src = 0 if it["src"] == "gpio" else 1
            return (OP_WAIT << 13) | (pol << 7) | (src << 5) | idx, 0, None
        if k == "in":
            return (OP_IN << 13) | (IN_SRC[it["src"]] << 5) | count(it["count"]), 0, None
        if k == "out":
            return (OP_OUT << 13) | (OUT_DST[it["dst"]] << 5) | count(it["count"]), 0, None
        if k in ("push", "pull"):
            arg = (0x80 if k == "pull" else 0) | (int(it["if"]) << 6) | (int(it["block"]) << 5)
            return (OP_PUSHPULL << 13) | arg, 0, None
        if k == "mov":
            return (OP_MOV << 13) | (MOV_DST[it["dst"]] << 5) | (it["op"] << 3) | \
                MOV_SRC[it["src"]], 0, None
        if k == "set":
            v = ev(it["value"])
            if not 0 <= v <= 8191:
                err(f"set value {v} must be 0 to 8191", line)
            return (OP_SET << 13) | (SET_DST[it["dst"]] << 5) | (v & 31), v >> 5, None
        if k == "crc":
            args = (CRC_BSRC[it["bsrc"]] << 3) | (CRC_DIR[it["dir"]] << 2)
            return (OP_EXT << 13) | (EXT_SUB["crc"] << 5) | args, 0, None
        if k in ("crcld", "crcrd", "fitrig"):
            return (OP_EXT << 13) | (EXT_SUB[k] << 5), 0, None
        err(f"unknown instruction {k}", line)


def assemble(text, defines=None, src=None):
    """Assemble pioasm_x source text. Returns a list of Program."""
    a = Assembler(defines, src)
    a.parse(text)
    if not a.progs:
        raise AsmError("no .program in the source", None, src)
    return a.build()


def assemble_file(path, defines=None):
    with open(path, encoding="utf-8") as f:
        return assemble(f.read(), defines, str(path))


def assemble_each(text, defines=None, src=None):
    """Assemble program by program: {name: Program or AsmError}. A file whose
    other programs use removed instructions still yields the clean ones
    (used by the pioasm encoder check)."""
    chunks, head, cur = [], [], None
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*\.program\b", line, re.I):
            cur = [line]
            chunks.append(cur)
        elif cur is None:
            head.append(line)
        else:
            cur.append(line)
    out = {}
    for chunk in chunks:
        name = chunk[0].split()[1]
        try:
            progs = assemble("".join(head + chunk), defines, src)
            out[name] = progs[0]
        except AsmError as e:
            out[name] = e
    return out


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def to_json(progs, global_public=None):
    def one(p):
        return {
            "name": p.name, "pioVersion": p.pio_version, "wrapTarget": p.wrap_target,
            "wrap": p.wrap, "origin": -1 if p.origin is None else p.origin,
            "publicSymbols": p.public_defines, "publicLabels": p.public_labels,
            "sideset": {"size": p.sideset_size, "optional": p.sideset_opt,
                        "pindirs": p.sideset_pindirs},
            "hints": p.hints, "plain": p.plain,
            "instructions": [{"hex": f"{w:08X}", "instruction": t}
                             for w, t in zip(p.words, p.texts)],
        }
    return {"assembler": "pioasm_x", "isa": 4, "publicSymbols": global_public or {},
            "programs": [one(p) for p in progs]}


def listing(progs):
    out = []
    for p in progs:
        ss = (f"{p.sideset_size}{' opt' if p.sideset_opt else ''}"
              f"{' pindirs' if p.sideset_pindirs else ''}") if p.sideset_size else "none"
        out.append(f".program {p.name}  ({len(p.words)} words, side-set {ss}, "
                   f"wrap {p.wrap_target}..{p.wrap})")
        names = {}
        for n, i in p.labels.items():
            names.setdefault(i, []).append(n)
        for i, (w, t) in enumerate(zip(p.words, p.texts)):
            lab = ",".join(names.get(i, []))
            out.append(f"  {i:3d}  {w >> 16:04X}_{w & 0xFFFF:04X}  {lab + ':' if lab else '':14s} {t}")
    return "\n".join(out) + "\n"


def _parse_defines(items):
    out = {}
    for d in items or []:
        if "=" not in d:
            raise SystemExit(f"-D {d}: expected NAME=VALUE")
        k, v = d.split("=", 1)
        out[k.strip()] = _num(v.strip())
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("input")
    ap.add_argument("output", nargs="?")
    ap.add_argument("-o", dest="fmt", choices=("listing", "json", "hex"), default="listing")
    ap.add_argument("-D", dest="defines", action="append", metavar="NAME=VALUE")
    args = ap.parse_args(argv)
    try:
        progs = assemble_file(args.input, _parse_defines(args.defines))
    except AsmError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.fmt == "json":
        text = json.dumps(to_json(progs), indent=2) + "\n"
    elif args.fmt == "hex":
        if len(progs) != 1:
            print("error: hex output needs a single program", file=sys.stderr)
            return 1
        text = "".join(f"{w:08X}\n" for w in progs[0].words)
    else:
        text = listing(progs)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
