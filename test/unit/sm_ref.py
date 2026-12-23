"""Cycle-level reference model of one PIO-inspired SM, for the pio_sm bench.

Written from docs/isa.md and docs/rtl-modules/pio_sm.md, not from the RTL.
It models what the
bench wraps around pio_sm: the 16.8 divider, the FIFO pair, the pin latches,
and an instruction memory read "instantly" at PC. The RTL reads a synchronous
SRAM at the next PC instead, so agreeing with this model cycle by cycle is
the check that the early fetch is invisible.

This is a test-local stand-in until the wrapped emulator in model/ exists.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "model"))
from isa_legality import is_reserved  # noqa: E402  (generated from isa/instructions.json)

M32 = 0xFFFFFFFF
STOPPED, RUNNING, FAULTED = 0, 1, 3
FAULT_NONE, FAULT_RESERVED, FAULT_PAGE = 0, 1, 2

# ---------------------------------------------------------------------------
# Profile (profile_t), packed MSB first as in docs/rtl-modules/pkg_pio_pkg.md
# ---------------------------------------------------------------------------
PROFILE_FIELDS = [
    ("entry_pc", 9), ("idle_pc", 9), ("clkdiv_int", 16), ("clkdiv_frac", 8),
    # exec
    ("pages", 16), ("wrap_bottom", 9), ("wrap_top", 9), ("jmp_pin", 3),
    ("side_en", 1), ("side_pindir", 1), ("status_sel", 1), ("status_n", 4),
    ("host16", 1),
    # shift
    ("autopush", 1), ("autopull", 1), ("push_thresh", 5), ("pull_thresh", 5),
    ("in_shiftdir", 1), ("out_shiftdir", 1), ("fjoin_tx", 1), ("fjoin_rx", 1),
    # pins
    ("out_base", 3), ("out_count", 4), ("set_base", 3), ("set_count", 4),
    ("sideset_base", 3), ("sideset_count", 3), ("in_base", 3),
]
assert sum(w for _, w in PROFILE_FIELDS) == 126

PROFILE_RESET = dict({n: 0 for n, _ in PROFILE_FIELDS},
                     clkdiv_int=1, pages=1, wrap_top=511, in_shiftdir=1, out_shiftdir=1)


def pack_profile(cfg):
    v = 0
    for name, w in PROFILE_FIELDS:
        f = cfg[name]
        assert 0 <= f < (1 << w), f"{name}={f} does not fit {w} bits"
        v = (v << w) | f
    return v


# ---------------------------------------------------------------------------
# Encoders (pioasm field layout plus the XT half)
# ---------------------------------------------------------------------------
def word(op, arg, dss=0, dlyhi=0, pg=0, opx=0):
    return (opx << 24) | (pg << 20) | (dlyhi << 16) | (op << 13) | (dss << 8) | arg


def jmp(cond, addr, pg=0, dss=0, dlyhi=0):
    return word(0, (cond << 5) | addr, dss, dlyhi, pg=pg)


def wait(pol, src, idx, dss=0, dlyhi=0):
    return word(1, (pol << 7) | (src << 5) | idx, dss, dlyhi)


def in_(src, n, dss=0, dlyhi=0):
    return word(2, (src << 5) | (n & 31), dss, dlyhi)


def out(dst, n, dss=0, dlyhi=0):
    return word(3, (dst << 5) | (n & 31), dss, dlyhi)


def push(iffull=0, block=1, dss=0, dlyhi=0):
    return word(4, (iffull << 6) | (block << 5), dss, dlyhi)


def pull(ifempty=0, block=1, dss=0, dlyhi=0):
    return word(4, 0x80 | (ifempty << 6) | (block << 5), dss, dlyhi)


def mov(dst, src, op=0, dss=0, dlyhi=0):
    return word(5, (dst << 5) | (op << 3) | src, dss, dlyhi)


def ext(sub, args=0, dss=0, dlyhi=0):
    return word(6, (sub << 5) | args, dss, dlyhi)


def set_(dst, value, dss=0, dlyhi=0):
    return word(7, (dst << 5) | (value & 31), dss, dlyhi, opx=value >> 5)


# Operand names
J_ALWAYS, J_NOT_X, J_X_DEC, J_NOT_Y, J_Y_DEC, J_X_NE_Y, J_PIN, J_NOT_OSRE = range(8)
W_GPIO, W_PIN, W_JMPPIN = 0, 1, 3
I_PINS, I_X, I_Y, I_NULL, I_ISR, I_OSR = 0, 1, 2, 3, 6, 7
O_PINS, O_X, O_Y, O_NULL, O_PINDIRS, O_PC, O_ISR = range(7)   # 111 reserved (was EXEC)
M_PINS, M_X, M_Y, M_PINDIRS, M_PC, M_ISR, M_OSR = 0, 1, 2, 3, 5, 6, 7  # 100 reserved
MS_PINS, MS_X, MS_Y, MS_NULL, MS_STATUS, MS_ISR, MS_OSR = 0, 1, 2, 3, 5, 6, 7
MOP_NONE, MOP_INV, MOP_REV = 0, 1, 2
S_PINS, S_X, S_Y, S_PINDIRS = 0, 1, 2, 4
E_CRC, E_CRCLD, E_CRCRD, E_FITRIG = 0, 1, 2, 3
B_OSR_LSB, B_OSR_MSB, B_IN_LAST = range(3)               # 11 reserved


def crc(bsrc, norm, dss=0, dlyhi=0):
    return ext(E_CRC, (bsrc << 3) | (norm << 2), dss, dlyhi)


def rotl8(v, b):
    return ((v << b) | (v >> (8 - b))) & 0xFF


def rotr8(v, b):
    return ((v >> b) | (v << (8 - b))) & 0xFF


def range_mask8(base, count):
    return sum(1 << ((base + k) % 8) for k in range(min(count, 8)))


def rev32(v):
    return int(f"{v:032b}"[::-1], 2)


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------
class Fifo:
    def __init__(self):
        self.q = []
        self.depth = 4

    def full(self):
        return len(self.q) >= self.depth

    def empty(self):
        return len(self.q) == 0


class SmRef:
    FIFO_DEPTH = 4

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or PROFILE_RESET)
        self.mem = {}
        self.pin_en, self.park_en, self.park_val = 0xFF, 0, 0
        self.reset()

    # -- reset values (rst_n) --
    def reset(self):
        self.state = STOPPED
        self.fault_cause = FAULT_NONE
        self.pc = 0
        self.x = self.y = self.isr = self.osr = 0
        self.isr_cnt, self.osr_cnt = 0, 32
        self.delay = 0
        self.crc = self.poly = 0
        self.in_last = 0
        self.stalled = self.idle = False
        self.div_cnt, self.div_acc = 0, 0
        self.tx, self.rx = Fifo(), Fifo()
        self.join_tx = self.join_rx = 0
        self.out = self.dir = 0
        self._set_depths()

    def _set_depths(self):
        d = self.FIFO_DEPTH
        jt, jr = self.join_tx, self.join_rx
        self.tx.depth = 0 if jr else (2 * d if jt else d)
        self.rx.depth = 0 if jt else (2 * d if jr else d)

    # -- one system cycle --
    def cycle(self, enable=0, restart=0, clear_fault=0,
              pins=0, txf_push=0, txf_wdata=0, rxf_pop=0):
        """Advance one clk edge. Returns the combinational outputs of the
        cycle (before the edge)."""
        c = self.cfg
        o = {"fetch_addr": None, "tx_pop": 0, "rx_push": 0, "ss_we": 0, "pw_we": 0,
             "evt_txstall": 0, "evt_rxstall": 0, "fi_trig": 0, "sm_en": 0}

        running = self.state == RUNNING

        # divider
        div_int = c["clkdiv_int"] or 65536
        sm_en = running and self.div_cnt == 0
        o["sm_en"] = int(sm_en)

        sm_cycle = sm_en and not restart
        issue = sm_cycle and self.delay == 0
        w = self.mem.get(self.pc, 0)
        page_bad = not (c["pages"] >> (self.pc >> 5)) & 1
        self.last = {"pc": self.pc, "word": w, "issue": issue,
                     "state": self.state, "isr_cnt": self.isr_cnt, "osr_cnt": self.osr_cnt,
                     "rx": len(self.rx.q), "tx": len(self.tx.q)}

        # FIFO flags at the start of the cycle
        tx_empty, rx_full = self.tx.empty(), self.rx.full()
        tx_head = self.tx.q[0] if self.tx.q else 0

        ex = None
        if issue:
            ex = self._execute(w, page_bad, pins, tx_empty, rx_full, tx_head)

        # side-set (applies on stalled cycles too, never on reserved words)
        ss_we = ss_val = 0
        pw_we = pw_val = pw_dir = 0
        if ex is not None and not ex["reserved"] and ex["ss_valid"]:
            ss_we = range_mask8(c["sideset_base"], ex["ss_width"])
            ss_val = rotl8(ex["ss_data"], c["sideset_base"])
        commit = ex is not None and ex["commit"]
        fault = ex is not None and ex["reserved"]
        if commit:
            pw_we, pw_val, pw_dir = ex["pw"]
        o["ss_we"], o["pw_we"] = ss_we, pw_we

        # next PC
        if restart:
            pc_d = c["entry_pc"]
        elif commit and ex["jump"] is not None:
            pc_d = ex["jump"]
        elif commit:
            pc_d = c["wrap_bottom"] if self.pc == c["wrap_top"] else (self.pc + 1) & 511
        else:
            pc_d = self.pc
        o["fetch_addr"] = pc_d

        # FIFO traffic of this cycle
        sm_pop = commit and ex["pop"]
        sm_push = commit and ex["push"]
        o["tx_pop"], o["rx_push"] = int(sm_pop), int(sm_push)
        o["fi_trig"] = int(commit and ex["trig"])
        if ex is not None and not ex["reserved"]:
            o["evt_txstall"] = int(ex["stall_tx"])
            o["evt_rxstall"] = int(ex["stall_rx"] or (commit and ex["drop_rx"]))

        # ---- edge ----
        # pins (pio_pin_latch): pins outside PIN_EN hold their park levels
        if restart:
            self.out, self.dir = self.park_val, self.park_en
        else:
            for p in range(8):
                b = 1 << p
                if not self.pin_en & b:
                    self.out = (self.out & ~b) | (self.park_val & b)
                    self.dir = (self.dir & ~b) | (self.park_en & b)
                    continue
                ssw = bool(ss_we & self.pin_en & b)
                pww = bool(pw_we & self.pin_en & b)
                if ssw and not c["side_pindir"]:
                    self.out = (self.out & ~b) | (ss_val & b)
                elif pww and not pw_dir:
                    self.out = (self.out & ~b) | (pw_val & b)
                if ssw and c["side_pindir"]:
                    self.dir = (self.dir & ~b) | (ss_val & b)
                elif pww and pw_dir:
                    self.dir = (self.dir & ~b) | (pw_val & b)

        # FIFOs (pio_fifo_pair): counts judged at the start of the cycle;
        # every RESTART flushes both and latches the join setting
        if restart:
            self.tx.q, self.rx.q = [], []
            self.join_tx, self.join_rx = c["fjoin_tx"], c["fjoin_rx"]
            self._set_depths()
        else:
            tx_full0 = self.tx.full()
            if sm_pop:
                assert self.tx.q, "model: SM popped an empty TX"
                self.tx.q.pop(0)
            if txf_push and not tx_full0:
                self.tx.q.append(txf_wdata & M32)
            rx_empty0 = self.rx.empty()
            if rxf_pop and not rx_empty0:
                self.rx.q.pop(0)
            if sm_push:
                assert len(self.rx.q) < self.rx.depth or rxf_pop, "model: SM pushed a full RX"
                self.rx.q.append(ex["push_word"] & M32)

        # divider (pio_clkdiv)
        if restart:
            self.div_cnt, self.div_acc = 0, 0
        elif running:
            if self.div_cnt == 0:
                s = self.div_acc + c["clkdiv_frac"]
                self.div_cnt = div_int - 1 + (s >> 8)
                self.div_acc = s & 0xFF
            else:
                self.div_cnt -= 1

        # state
        if fault:
            self.state = FAULTED
            self.fault_cause = FAULT_PAGE if page_bad else FAULT_RESERVED
        elif self.state == FAULTED:
            if clear_fault:
                self.state, self.fault_cause = STOPPED, FAULT_NONE
        else:
            self.state = RUNNING if enable else STOPPED

        self.pc = pc_d

        if restart:
            self.x = self.y = self.isr = self.osr = 0
            self.isr_cnt, self.osr_cnt = 0, 32
            self.delay = 0
            self.crc = self.poly = 0
            self.in_last = 0
            self.stalled = self.idle = False
            return o

        if commit:
            for k in ("x", "y", "isr", "osr", "isr_cnt", "osr_cnt", "crc", "poly", "in_last"):
                setattr(self, k, ex[k])

        if commit:
            self.delay = ex["delay"]
        elif sm_cycle and self.delay:
            self.delay -= 1

        if issue:
            self.stalled = ex["stall"]
            self.idle = ex["stall"] and self.last["pc"] == c["idle_pc"]
        return o

    # -- evaluate one instruction word --
    def _execute(self, w, page_bad, pins, tx_empty, rx_full, tx_head):
        """Evaluate one word. r["reserved"] means the word faults: a reserved
        encoding, or PC in a page outside PAGES."""
        c = self.cfg
        r = {"reserved": is_reserved(w) or page_bad, "commit": False, "stall": False,
             "stall_tx": False, "stall_rx": False}

        op, dss, args = (w >> 13) & 7, (w >> 8) & 31, w & 0xFF
        dlyhi, pg, opx = (w >> 16) & 15, (w >> 20) & 15, (w >> 24) & 0xFF

        # side-set / delay split
        n_ss, opt = c["sideset_count"], c["side_en"]
        dly_bits = 5 - n_ss
        r["delay"] = (dlyhi << dly_bits) | (dss & ((1 << dly_bits) - 1))
        r["ss_valid"] = n_ss != 0 and (not opt or (dss >> 4) & 1)
        r["ss_width"] = n_ss - opt
        r["ss_data"] = ((dss & 15) if opt else dss) >> dly_bits
        if r["reserved"]:
            return r

        x, y, isr, osr = self.x, self.y, self.isr, self.osr
        isr_cnt, osr_cnt = self.isr_cnt, self.osr_cnt
        crc_v, poly = self.crc, self.poly
        in_last = self.in_last
        jump = None
        pop = push_ = drop_rx = trig = False
        push_word = isr
        pw = (0, 0, 0)

        push_th = c["push_thresh"] or 32
        pull_th = c["pull_thresh"] or 32
        in_pins = rotr8(pins, c["in_base"])        # bits 31:8 read 0
        page = self.pc & 0x1E0

        def pins_write(val, base, count, is_dir):
            return (range_mask8(base, count), rotl8(val & 0xFF, base), is_dir)

        stall = stall_tx = stall_rx = False
        n = (args & 31) or 32
        sd = (args >> 5) & 7

        if op == 0:  # JMP
            cond, addr = args >> 5, args & 31
            taken = {
                J_ALWAYS: True, J_NOT_X: x == 0, J_X_DEC: x != 0, J_NOT_Y: y == 0,
                J_Y_DEC: y != 0, J_X_NE_Y: x != y, J_PIN: bool((pins >> c["jmp_pin"]) & 1),
                J_NOT_OSRE: osr_cnt < pull_th}[cond]
            if cond == J_X_DEC:
                x = (x - 1) & M32
            if cond == J_Y_DEC:
                y = (y - 1) & M32
            if taken:
                jump = ((((self.pc >> 5) + pg) & 15) << 5) | addr
        elif op == 1:  # WAIT
            pol, src, idx = args >> 7, (args >> 5) & 3, args & 31
            if src == W_GPIO:
                bit = (pins >> (idx & 7)) & 1
            elif src == W_PIN:
                bit = (in_pins >> (idx & 7)) & 1
            else:
                bit = (pins >> ((c["jmp_pin"] + (idx & 3)) & 7)) & 1
            stall = bit != pol
        elif op == 2:  # IN
            src = {I_PINS: in_pins, I_X: x, I_Y: y, I_NULL: 0, I_ISR: isr, I_OSR: osr}[sd]
            data = src & ((1 << n) - 1)
            if c["in_shiftdir"]:
                new = ((isr >> n) | (data << (32 - n))) & M32
            else:
                new = ((isr << n) | data) & M32
            cnt = min(isr_cnt + n, 32)
            in_last = (new >> 31) & 1 if c["in_shiftdir"] else new & 1
            if c["autopush"] and cnt >= push_th:
                if rx_full:
                    stall = stall_rx = True
                else:
                    push_, push_word, isr, isr_cnt = True, new, 0, 0
            else:
                isr, isr_cnt = new, cnt
        elif op == 3:  # OUT
            src_osr, src_cnt = osr, osr_cnt
            if c["autopull"] and osr_cnt >= pull_th:
                if tx_empty:
                    stall = stall_tx = True
                else:
                    pop, src_osr, src_cnt = True, tx_head, 0
            if not stall:
                if c["out_shiftdir"]:
                    data = src_osr & ((1 << n) - 1)
                    osr = (src_osr >> n) & M32
                else:
                    data = src_osr >> (32 - n)
                    osr = (src_osr << n) & M32
                osr_cnt = min(src_cnt + n, 32)
                if sd == O_PINS:
                    pw = pins_write(data, c["out_base"], c["out_count"], 0)
                elif sd == O_X:
                    x = data
                elif sd == O_Y:
                    y = data
                elif sd == O_PINDIRS:
                    pw = pins_write(data, c["out_base"], c["out_count"], 1)
                elif sd == O_PC:
                    jump = page | (data & 31)
                elif sd == O_ISR:
                    isr, isr_cnt = data, n
        elif op == 4:  # PUSH / PULL
            is_pull, if_flag, block = args >> 7, (args >> 6) & 1, (args >> 5) & 1
            if is_pull:
                noop = (if_flag or c["autopull"]) and osr_cnt < pull_th
                if not noop:
                    if tx_empty:
                        if block:
                            stall = stall_tx = True
                        else:
                            osr, osr_cnt = x, 0
                    else:
                        pop, osr, osr_cnt = True, tx_head, 0
            else:
                noop = if_flag and isr_cnt < push_th
                if not noop:
                    if rx_full:
                        if block:
                            stall = stall_rx = True
                        else:
                            drop_rx, isr, isr_cnt = True, 0, 0
                    else:
                        push_, push_word, isr, isr_cnt = True, isr, 0, 0
        elif op == 5:  # MOV
            mop, src = (args >> 3) & 3, args & 7
            lvl = len(self.rx.q) if c["status_sel"] else len(self.tx.q)
            v = {MS_PINS: in_pins, MS_X: x, MS_Y: y, MS_NULL: 0,
                 MS_STATUS: M32 if lvl < c["status_n"] else 0, MS_ISR: isr, MS_OSR: osr}[src]
            if mop == MOP_INV:
                v = ~v & M32
            elif mop == MOP_REV:
                v = rev32(v)
            if sd == M_PINS:
                pw = pins_write(v, c["out_base"], c["out_count"], 0)
            elif sd == M_X:
                x = v
            elif sd == M_Y:
                y = v
            elif sd == M_PINDIRS:
                pw = pins_write(v, c["out_base"], c["out_count"], 1)
            elif sd == M_PC:
                jump = page | (v & 31)
            elif sd == M_ISR:
                isr, isr_cnt = v, 0
            else:
                osr, osr_cnt = v, 0
        elif op == 6:  # EXT
            sub = args >> 5
            if sub == E_CRC:
                bsrc, norm = (args >> 3) & 3, (args >> 2) & 1
                # OSR sources: the bit the next OUT shifts, looking through a
                # pending autopull (and stalling on an empty TX like the OUT)
                refill = c["autopull"] and osr_cnt >= pull_th
                nxt = tx_head if refill else osr
                if bsrc != B_IN_LAST and refill and tx_empty:
                    stall = stall_tx = True
                b = {B_OSR_LSB: nxt & 1, B_OSR_MSB: nxt >> 31, B_IN_LAST: in_last}[bsrc]
                if stall:
                    pass
                elif norm:
                    fb = (crc_v >> 31) ^ b
                    crc_v = ((crc_v << 1) & M32) ^ (poly if fb else 0)
                else:
                    fb = (crc_v & 1) ^ b
                    crc_v = (crc_v >> 1) ^ (poly if fb else 0)
            elif sub == E_CRCLD:
                crc_v, poly = x, y
            elif sub == E_CRCRD:
                x = crc_v
            else:
                trig = True
        else:  # SET
            v = (opx << 5) | (args & 31)
            if sd == S_PINS:
                pw = pins_write(v, c["set_base"], c["set_count"], 0)
            elif sd == S_X:
                x = v
            elif sd == S_Y:
                y = v
            else:
                pw = pins_write(v, c["set_base"], c["set_count"], 1)

        r.update(stall=stall, stall_tx=stall_tx, stall_rx=stall_rx, commit=not stall,
                 x=x, y=y, isr=isr, osr=osr, isr_cnt=isr_cnt, osr_cnt=osr_cnt,
                 crc=crc_v, poly=poly, in_last=in_last, jump=jump,
                 pop=pop, push=push_, push_word=push_word, drop_rx=drop_rx, trig=trig,
                 pw=pw)
        return r
