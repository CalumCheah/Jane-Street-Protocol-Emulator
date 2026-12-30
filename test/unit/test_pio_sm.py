"""Unit tests for pio_sm (src/pio_sm.sv), through unit/pio_sm_tb.sv.

The wrapper connects the core to the real instruction SRAM (pio_imem over
IHP's behavioral macro), the divider, the FIFOs and the pin latches. Every
cycle of every test is compared with the reference model in sm_ref.py: the
combinational outputs (fetch_addr, FIFO strobes, pin write masks, events)
before the edge, and PC, state, registers, FIFOs and pin latches after it.
Directed tests add explicit expectations on top, written from the docs.
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

import sm_ref as R
from sm_ref import (PROFILE_RESET, SmRef, crc, ext, in_, jmp, mov, out, pack_profile,
                    pull, push, set_, wait)

CLK_NS = 10


class SmBench:
    """RTL and model in lockstep, one system cycle per step()."""

    def __init__(self, dut, cfg=None, pin_en=0xFF, park_en=0x00, park_val=0x00):
        self.dut = dut
        # Benches allow every page unless a test narrows PAGES.
        self.cfg = dict(PROFILE_RESET, pages=0xFFFF)
        self.cfg.update(cfg or {})
        self.model = SmRef(self.cfg)
        self.model.pin_en, self.model.park_en, self.model.park_val = pin_en, park_en, park_val
        self.pin_en, self.park_en, self.park_val = pin_en, park_en, park_val
        self.enable = 0
        self.pins = 0
        self.cycles = 0
        self.rx_log = []      # every word the bench popped from RX
        self.dbg = False
        self.prev_pins = (self.model.out, self.model.dir)  # PROTOTYPE

    async def start(self, program=None):
        """Reset, then load all 512 words through the host port: `program`
        ({addr: word}), and word 0 (jmp to the page start) everywhere else,
        so no instruction is ever read from an unwritten (X) SRAM word."""
        d = self.dut
        for name in ("host_own", "host_we", "host_re", "host_addr", "host_wdata", "enable",
                     "restart_pulse", "clear_fault_pulse", "pins_in", "txf_push", "txf_wdata", "rxf_pop"):
            getattr(d, name).value = 0
        d.cfg_bits.value = pack_profile(self.cfg)
        d.pin_en.value, d.park_en.value, d.park_val.value = self.pin_en, self.park_en, self.park_val
        d.rst_n.value = 0
        for _ in range(3):
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        # Load while stopped; the SM does nothing, so the model needs no steps.
        image = {a: 0 for a in range(512)}
        image.update(program or {})
        for addr, w in sorted(image.items()):
            d.host_own.value, d.host_we.value = 1, 1
            d.host_addr.value, d.host_wdata.value = addr, w
            self.model.mem[addr] = w
            await FallingEdge(d.clk)
        d.host_own.value, d.host_we.value = 0, 0
        await FallingEdge(d.clk)
        self.dbg = bool(int(d.dbg_valid.value))

    def set_cfg(self, **fields):
        """Change profile fields (takes effect from the next step)."""
        self.cfg.update(fields)
        self.model.cfg = self.cfg
        self.dut.cfg_bits.value = pack_profile(self.cfg)

    async def step(self, restart=0, clear_fault=0, txf=None, rxf_pop=0,
                   host_write=None, host_read=None, pins=None):
        """One cycle. Call with the clock low (after a falling edge)."""
        d, m = self.dut, self.model
        if pins is not None:
            self.pins = pins
        if txf is not None:
            assert not m.tx.full(), "bench: TX push while the model says full"
        if rxf_pop:
            assert not m.rx.empty(), "bench: RX pop while the model says empty"
            self.rx_log.append(m.rx.q[0])
        d.enable.value = self.enable
        d.restart_pulse.value = restart
        d.clear_fault_pulse.value = clear_fault
        d.pins_in.value = self.pins
        d.txf_push.value = int(txf is not None)
        d.txf_wdata.value = txf or 0
        d.rxf_pop.value = rxf_pop
        hw = host_write is not None
        hr = host_read is not None
        d.host_own.value = int(hw or hr)
        d.host_we.value = int(hw)
        d.host_re.value = int(hr)
        d.host_addr.value = host_write[0] if hw else (host_read if hr else 0)
        d.host_wdata.value = host_write[1] if hw else 0

        o = m.cycle(enable=self.enable, restart=restart, clear_fault=clear_fault,
                    pins=self.pins, txf_push=int(txf is not None), txf_wdata=txf or 0,
                    rxf_pop=rxf_pop)
        if hw:
            m.mem[host_write[0]] = host_write[1]

        await Timer(1, unit="ns")
        last = m.last
        tag = (f"cycle {self.cycles} (pc {last['pc']:#05x} word {last['word']:#010x} "
               f"issue {int(last['issue'])} state {last['state']} "
               f"isr_cnt {last['isr_cnt']} osr_cnt {last['osr_cnt']} rx {last['rx']} "
               f"tx {last['tx']})")
        got = {"fetch_addr": int(d.fetch_addr.value), "tx_pop": int(d.tx_pop.value),
               "rx_push": int(d.rx_push.value), "ss_we": int(d.ss_we.value),
               "pw_we": int(d.pw_we.value), "evt_txstall": int(d.evt_txstall.value),
               "evt_rxstall": int(d.evt_rxstall.value), "fi_trig": int(d.fi_trig_pulse.value),
               "sm_en": int(d.sm_en.value)}
        if self.dbg:
            assert int(d.dbg_issue.value) == int(bool(last["issue"])), f"{tag}: issue"
            if last["issue"]:
                g = int(d.dbg_word.value)
                assert g == last["word"], f"{tag}: executing {g:#010x}, model {last['word']:#010x}"
        # PROTOTYPE: pin writes (ss_we, pw_we) land one cycle after the model's.
        prev = getattr(self, "prev_o", {"ss_we": 0, "pw_we": 0})
        self.prev_o = {"ss_we": o["ss_we"], "pw_we": o["pw_we"]}
        for k, v in got.items():
            ref = prev[k] if k in ("ss_we", "pw_we") else o[k]
            assert v == ref, f"{tag}: {k} = {v:#x}, model {ref:#x}"

        await RisingEdge(d.clk)
        await ReadOnly()
        self.check(tag)
        self.cycles += 1
        await FallingEdge(d.clk)
        return o

    def check(self, tag):
        d, m = self.dut, self.model
        want = {"pc": m.pc, "state": m.state, "fault_cause": m.fault_cause,
                # PROTOTYPE: enabled pins one cycle behind the model; parked pins (outside
                # PIN_EN) are forced every cycle and do not lag.
                "out_q": (self.prev_pins[0] & self.pin_en) | (m.out & ~self.pin_en & 0xFF),
                "dir_q": (self.prev_pins[1] & self.pin_en) | (m.dir & ~self.pin_en & 0xFF),
                "tx_level": len(m.tx.q), "rx_level": len(m.rx.q),
                "txf_full": int(m.tx.full()), "rxf_empty": int(m.rx.empty()),
                "stalled": int(m.stalled), "idle": int(m.idle),
                "running": int(m.state == R.RUNNING)}
        if m.rx.q:
            want["rxf_rdata"] = m.rx.q[0]
        if self.dbg:
            want.update(dbg_x=m.x, dbg_y=m.y, dbg_isr=m.isr, dbg_osr=m.osr,
                        dbg_isr_cnt=m.isr_cnt, dbg_osr_cnt=m.osr_cnt, dbg_delay=m.delay,
                        dbg_crc=m.crc, dbg_poly=m.poly, dbg_in_last=m.in_last)
        self.prev_pins = (m.out, m.dir)   # PROTOTYPE: pins one cycle behind the model
        for k, v in want.items():
            g = int(getattr(d, k).value)
            assert g == v, f"{tag}: {k} = {g:#x}, model {v:#x}"

    async def go(self, entry=None):
        """RESTART and ENABLE in one cycle (one CTRL write)."""
        if entry is not None:
            self.set_cfg(entry_pc=entry)
        self.enable = 1
        return await self.step(restart=1)

    async def run(self, n, **kw):
        outs = []
        for _ in range(n):
            outs.append(await self.step(**kw))
        return outs


def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())


def at(base, words):
    return {base + i: w for i, w in enumerate(words)}


# ---------------------------------------------------------------------------
# Fetch, PC, delay
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_blink_timing(dut):
    """Blink in page 3: high for d+1 SM cycles, low for d+2 (the JMP), at any divider."""
    start_clock(dut)
    for div, d in ((1, 3), (3, 6)):
        b = SmBench(dut, cfg={"set_base": 2, "set_count": 1, "clkdiv_int": div,
                              "wrap_bottom": 0x61, "wrap_top": 0x63})
        prog = at(0x60, [set_(R.S_PINDIRS, 1), set_(R.S_PINS, 1, dss=d),
                         set_(R.S_PINS, 0, dss=d), jmp(R.J_ALWAYS, 1)])
        await b.start(prog)
        await b.go(entry=0x60)
        levels = [(b.model.out >> 2) & 1]
        for _ in range(div * 60):
            await b.step()
            levels.append((b.model.out >> 2) & 1)
        assert b.model.dir == 0x04
        edges = [i for i in range(1, len(levels)) if levels[i] != levels[i - 1]]
        widths = [edges[i + 1] - edges[i] for i in range(len(edges) - 1)]
        assert widths[0] == div * (d + 1) and widths[1] == div * (d + 2), widths
        assert all(w == widths[i % 2] for i, w in enumerate(widths)), widths


@cocotb.test()
async def test_restart_fetches_entry_pc(dut):
    """fetch_addr is ENTRY_PC in the RESTART cycle; the entry word runs next cycle."""
    start_clock(dut)
    prog = at(0x1E0, [set_(R.S_X, 0x15), set_(R.S_Y, 0x0A)])
    prog.update(at(0x000, [set_(R.S_X, 1)]))
    b = SmBench(dut)
    await b.start(prog)
    o = await b.go(entry=0x1E0)
    assert o["fetch_addr"] == 0x1E0
    await b.step()
    assert b.model.x == 0x15 and int(dut.pc.value) == 0x1E1
    # Restart into a different entry while running.
    b.set_cfg(entry_pc=0x000)
    o = await b.step(restart=1)
    assert o["fetch_addr"] == 0
    await b.step()
    assert b.model.x == 1


@cocotb.test()
async def test_resume_after_host_access(dut):
    """Stop, the host reads elsewhere and rewrites the word at PC; resume runs the new word."""
    start_clock(dut)
    prog = at(0, [set_(R.S_X, 1), set_(R.S_X, 2), set_(R.S_X, 3), jmp(R.J_ALWAYS, 0)])
    b = SmBench(dut)
    await b.start(prog)
    await b.go(entry=0)
    await b.run(2)
    b.enable = 0
    await b.step()                       # ENABLE low takes effect on this edge
    pc = b.model.pc
    await b.step(host_read=0x100)
    await b.step(host_write=(pc, set_(R.S_X, 0x1F)))
    await b.step()
    b.enable = 1
    await b.step()                       # ENABLE takes effect
    await b.step()
    assert b.model.x == 0x1F, "the rewritten word must be the first one run"


@cocotb.test()
async def test_jmp_pages_and_wrap(dut):
    """XT page offsets (mod 16), X--, !X, and wrap only when no jump is taken."""
    start_clock(dut)
    prog = {}
    prog.update(at(0x020, [set_(R.S_X, 2), jmp(R.J_ALWAYS, 5, pg=3)]))          # -> 0x085
    prog.update(at(0x085, [jmp(R.J_X_DEC, 5), jmp(R.J_ALWAYS, 1, pg=15)]))     # loop; -> 0x061
    prog.update(at(0x061, [set_(R.S_Y, 7), jmp(R.J_NOT_X, 4), set_(R.S_Y, 9)]))  # 0x063 = wrap_top
    prog.update(at(0x050, [set_(R.S_Y, 30), jmp(R.J_ALWAYS, 0x10), jmp(R.J_ALWAYS, 0x13)]))
    b = SmBench(dut, cfg={"wrap_top": 0x063, "wrap_bottom": 0x050})
    await b.start(prog)
    await b.go(entry=0x020)
    trace = []
    for _ in range(12):
        await b.step()
        trace.append(b.model.pc)
    assert trace == [0x021, 0x085, 0x085, 0x085, 0x086, 0x061, 0x062, 0x063,
                     0x050, 0x051, 0x050, 0x051], [hex(t) for t in trace]
    assert b.model.x == 0xFFFFFFFF and b.model.y == 30
    # A taken jump at WRAP_TOP is not wrapped.
    b2 = SmBench(dut, cfg={"wrap_top": 0x001, "wrap_bottom": 0x000})
    await b2.start(at(0, [set_(R.S_X, 1), jmp(R.J_ALWAYS, 7)]))
    await b2.go(entry=0)
    await b2.run(2)
    assert b2.model.pc == 7


@cocotb.test()
async def test_long_delays(dut):
    """9-bit delay {DLYHI, low bits}: 511 with no side-set, 127 with 2 side-set bits."""
    start_clock(dut)
    for ss, dly in ((0, 511), (0, 300), (2, 127), (2, 77), (5, 15)):
        dly_bits = 5 - ss
        b = SmBench(dut, cfg={"sideset_count": ss, "sideset_base": 4,
                              "set_base": 3, "set_count": 1})
        lo, hi = dly & ((1 << dly_bits) - 1), dly >> dly_bits
        prog = at(0, [set_(R.S_PINS, 1, dss=lo, dlyhi=hi), set_(R.S_PINS, 0), jmp(R.J_ALWAYS, 2)])
        await b.start(prog)
        await b.go(entry=0)
        n = 0
        for _ in range(10):
            if b.model.out & 8:
                break
            await b.step()
        while b.model.out & 8 and n < 600:
            await b.step()
            n += 1
        assert n == dly + 1, f"side-set {ss}, delay {dly}: high for {n} cycles"


# ---------------------------------------------------------------------------
# Side-set, WAIT, SET
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_sideset_on_stall(dut):
    """Side-set applies on every stalled cycle; the delay starts when the WAIT completes."""
    start_clock(dut)
    b = SmBench(dut, cfg={"sideset_count": 2, "side_en": 1, "sideset_base": 4})
    # side_en: dss = {en, 1 data bit, 3 delay bits}
    prog = at(0, [wait(1, R.W_GPIO, 3, dss=0b11010), mov(R.M_X, R.MS_NULL, R.MOP_INV, dss=0b00000),
                  jmp(R.J_ALWAYS, 2)])
    await b.start(prog)
    await b.go(entry=0)
    for _ in range(5):
        o = await b.step(pins=0x00)
        assert o["ss_we"] == 0x10 and b.model.pc == 0 and b.model.stalled
    assert b.model.out == 0x10
    await b.step(pins=0x08)              # WAIT completes, delay 2 starts
    assert b.model.pc == 1 and not b.model.stalled
    await b.run(2, pins=0x00)            # delay cycles: no side-set, nothing runs
    assert b.model.x == 0
    await b.step()
    assert b.model.x == 0xFFFFFFFF


@cocotb.test()
async def test_wait_sources(dut):
    """WAIT GPIO (absolute), PIN (IN_BASE, mod 8) and JMPPIN (JMP_PIN + idx[1:0], mod 8)."""
    start_clock(dut)
    b = SmBench(dut, cfg={"in_base": 6, "jmp_pin": 7})
    prog = at(0, [wait(1, R.W_GPIO, 5), wait(0, R.W_PIN, 3), wait(1, R.W_JMPPIN, 2),
                  set_(R.S_X, 1), jmp(R.J_ALWAYS, 4)])
    await b.start(prog)
    await b.go(entry=0)
    await b.run(3, pins=0x00)
    assert b.model.pc == 0
    await b.step(pins=0x20)              # pin 5
    assert b.model.pc == 1
    await b.run(2, pins=0x22)            # PIN 3 from base 6 = pin 1, high: stall
    assert b.model.pc == 1
    await b.step(pins=0x00)
    assert b.model.pc == 2
    await b.run(2, pins=0x01)            # JMPPIN 7 + 2 = pin 1 (mod 8)
    assert b.model.pc == 2
    await b.step(pins=0x02)
    assert b.model.pc == 3


@cocotb.test()
async def test_set_literal_13bit(dut):
    """SET X takes {OPX, data}: 0 to 8191. SET PINS uses the low SET_COUNT bits."""
    start_clock(dut)
    b = SmBench(dut, cfg={"set_base": 6, "set_count": 3})
    prog = at(0, [set_(R.S_X, 5000), set_(R.S_Y, 8191), mov(R.M_ISR, R.MS_X), push(),
                  mov(R.M_ISR, R.MS_Y), push(), set_(R.S_PINS, 0b10101 | (0x1F << 5)),
                  jmp(R.J_ALWAYS, 7)])
    await b.start(prog)
    await b.go(entry=0)
    await b.run(10)
    assert b.model.rx.q == [5000, 8191]
    assert b.model.out == rotl(0b101, 6) & R.range_mask8(6, 3)


def rotl(v, s):
    return R.rotl8(v & 0xFF, s)


# ---------------------------------------------------------------------------
# Shift path and FIFOs
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_autopull_out_pins(dut):
    """OUT PINS, 8 with autopull: a refill happens inside the OUT; stall while TX is empty."""
    start_clock(dut)
    b = SmBench(dut, cfg={"autopull": 1, "pull_thresh": 16, "out_count": 8, "out_base": 0})
    prog = at(0, [out(R.O_PINS, 8), jmp(R.J_ALWAYS, 0)])
    await b.start(prog)
    await b.go(entry=0)
    o = await b.step()
    assert b.model.stalled and b.model.idle and o["evt_txstall"]
    await b.step(txf=0xA5C3)
    seen = []
    for _ in range(12):
        await b.step()
        seen.append(b.model.out)
    assert 0xC3 in seen and 0xA5 in seen
    assert b.model.idle


@cocotb.test()
async def test_push_pull_variants(dut):
    """IFFULL/IFEMPTY no-ops, non-blocking PULL loads X, non-blocking PUSH drops a word."""
    start_clock(dut)
    b = SmBench(dut, cfg={"push_thresh": 8})
    prog = at(0, [
        set_(R.S_X, 0x1234 & 0x1FFF),
        pull(block=0),                   # TX empty: OSR <- X
        mov(R.M_Y, R.MS_OSR),
        in_(R.I_X, 4), push(iffull=1),   # 4 < 8: no-op
        in_(R.I_X, 4), push(iffull=1),   # 8: push
        push(), push(), push(),          # fill RX (4 deep)
        set_(R.S_X, 3), mov(R.M_ISR, R.MS_X),
        push(block=0),                   # RX full: dropped, ISR cleared
        jmp(R.J_ALWAYS, 13)])
    await b.start(prog)
    await b.go(entry=0)
    outs = await b.run(20)
    assert b.model.y == 0x1234 & 0x1FFF
    assert len(b.model.rx.q) == 4 and b.model.isr == 0
    assert any(o["evt_rxstall"] for o in outs), "a dropped PUSH sets the RX stall event"


@cocotb.test()
async def test_in_out_shift_directions(dut):
    """IN/OUT both directions, counts 1 to 32, autopush thresholds (checked by the model)."""
    start_clock(dut)
    rng = random.Random(7)
    for in_dir, out_dir in ((1, 1), (0, 0), (1, 0), (0, 1)):
        b = SmBench(dut, cfg={"in_shiftdir": in_dir, "out_shiftdir": out_dir,
                              "autopush": 1, "push_thresh": 24})
        words = [pull()]
        for _ in range(12):
            words.append(out(rng.choice([R.O_X, R.O_Y, R.O_ISR, R.O_NULL]), rng.randrange(32)))
            words.append(in_(rng.choice([R.I_X, R.I_Y, R.I_OSR, R.I_NULL, R.I_ISR]), rng.randrange(32)))
        words.append(jmp(R.J_ALWAYS, 0))
        await b.start(at(0, words))
        await b.go(entry=0)
        for _ in range(120):
            await b.step(txf=rng.getrandbits(32) if not b.model.tx.full() else None,
                         rxf_pop=int(not b.model.rx.empty() and rng.random() < 0.5))


@cocotb.test()
async def test_mov_status_and_ops(dut):
    """MOV STATUS (TX or RX level < N), invert, bit-reverse, MOV PINS from IN_BASE."""
    start_clock(dut)
    b = SmBench(dut, cfg={"status_sel": 0, "status_n": 2, "in_base": 3})
    prog = at(0, [mov(R.M_X, R.MS_STATUS), mov(R.M_ISR, R.MS_X), push(),
                  mov(R.M_Y, R.MS_PINS, R.MOP_REV), mov(R.M_ISR, R.MS_Y, R.MOP_INV), push(),
                  jmp(R.J_ALWAYS, 6)])
    await b.start(prog)
    # RESTART flushes the FIFOs, so preload TX between RESTART and ENABLE.
    b.set_cfg(entry_pc=0)
    await b.step(restart=1)
    await b.step(txf=1)
    await b.step(txf=2)
    b.enable = 1
    await b.step()
    await b.run(8, pins=0b1011_0000)
    want_y = R.rev32(R.rotr8(0b1011_0000, 3))
    assert b.model.rx.q == [0, ~want_y & 0xFFFFFFFF]


# ---------------------------------------------------------------------------
# Removed EXEC forms, page guard, fault cause
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_exec_forms_fault(dut):
    """OUT dst 111 and MOV dst 100 (EXEC on RP2040) are reserved and fault."""
    start_clock(dut)
    for w in (out(7, 16), mov(4, R.MS_X)):
        b = SmBench(dut, cfg={"sideset_count": 1})
        await b.start(at(0x40, [set_(R.S_X, 3, dss=0x10), w, set_(R.S_X, 9)]))
        await b.go(entry=0x40)
        await b.step()
        o = await b.step()
        assert b.model.state == R.FAULTED and b.model.pc == 0x41 and b.model.x == 3
        assert o["ss_we"] == 0
        assert int(dut.fault_cause.value) == R.FAULT_RESERVED


@cocotb.test()
async def test_page_guard(dut):
    """Running off the end of the last page in PAGES faults on the first word
    of the next page, with cause FAULT_PAGE; CLEAR resets the cause."""
    start_clock(dut)
    b = SmBench(dut, cfg={"pages": 0b0100})                 # page 2 only
    prog = at(0x5E, [set_(R.S_X, 1), set_(R.S_Y, 2)])       # 0x60 is page 3
    prog[0x60] = set_(R.S_X, 7)                             # legal, but not in PAGES
    await b.start(prog)
    await b.go(entry=0x5E)
    await b.run(2)
    assert b.model.pc == 0x60 and b.model.state == R.RUNNING
    o = await b.step()
    assert b.model.state == R.FAULTED and b.model.pc == 0x60 and b.model.x == 1
    assert o["ss_we"] == 0 and o["pw_we"] == 0
    assert int(dut.fault_cause.value) == R.FAULT_PAGE
    b.enable = 0
    await b.step(clear_fault=1)
    assert b.model.state == R.STOPPED and int(dut.fault_cause.value) == R.FAULT_NONE
    # Adding page 3 lets the same word run on resume.
    b.set_cfg(pages=0b1100)
    b.enable = 1
    await b.run(2)
    assert b.model.x == 7


# ---------------------------------------------------------------------------
# IDLE_PC, FIFO flush on RESTART
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_idle_pc(dut):
    """IDLE is set only while stalled at IDLE_PC: not on a WAIT elsewhere, not
    on an autopull OUT that runs dry mid-frame."""
    start_clock(dut)
    b = SmBench(dut, cfg={"idle_pc": 0x22, "autopull": 1, "pull_thresh": 8})
    prog = at(0x20, [wait(1, R.W_GPIO, 0), set_(R.S_X, 1), pull(), out(R.O_X, 8),
                     out(R.O_X, 8), jmp(R.J_ALWAYS, 2)])
    await b.start(prog)
    await b.go(entry=0x20)
    await b.run(3, pins=0)
    assert b.model.stalled and not b.model.idle             # WAIT at 0x20
    await b.run(3, pins=1)                                  # WAIT, SET, PULL stalls
    assert b.model.pc == 0x22 and b.model.stalled and b.model.idle
    await b.step(txf=0x1234)                                # PULL still stalls this cycle
    await b.run(6)                                          # PULL, OUT, then the 2nd OUT runs dry
    assert b.model.pc == 0x24 and b.model.stalled and not b.model.idle, \
        "an autopull stall mid-frame is not IDLE"


@cocotb.test()
async def test_restart_flushes_fifos(dut):
    """Every RESTART empties both FIFOs. To preload TX: RESTART, fill, ENABLE."""
    start_clock(dut)
    b = SmBench(dut)
    await b.start(at(0, [pull(), mov(R.M_ISR, R.MS_OSR), push(), jmp(R.J_ALWAYS, 0)]))
    await b.step(txf=11)
    await b.step(txf=12)
    assert len(b.model.tx.q) == 2
    await b.step(restart=1)                                 # CTRL {RESTART}, stays stopped
    assert int(dut.tx_level.value) == 0 and b.model.state == R.STOPPED
    await b.step(txf=21)
    await b.step(txf=22)
    b.enable = 1
    await b.step()                                          # CTRL {ENABLE}
    for _ in range(20):
        await b.step()
    assert b.model.rx.q == [21, 22]
    await b.step(restart=1)                                 # running: RX flushed too
    assert int(dut.rx_level.value) == 0


# ---------------------------------------------------------------------------
# EXT CRC across autopull / autopush boundaries
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_crc_lookahead_autopull(dut):
    """CRC from the OSR reads the bit the next OUT shifts, even when that OUT
    will autopull a new word, and stalls on an empty TX like the OUT."""
    start_clock(dut)
    rng = random.Random(5)
    for out_dir, bsrc in ((1, R.B_OSR_LSB), (0, R.B_OSR_MSB)):
        b = SmBench(dut, cfg={"autopull": 1, "pull_thresh": 0, "out_shiftdir": out_dir})
        await b.start(at(0, [
            set_(R.S_X, 0), set_(R.S_Y, 1), ext(R.E_CRCLD),  # CRC = 0, POLY = 1
            set_(R.S_X, 31),
            crc(bsrc, 0),                                    # 4
            out(R.O_NULL, 1),
            jmp(R.J_X_DEC, 4),
            ext(R.E_CRCRD), mov(R.M_ISR, R.MS_X), push(),
            jmp(R.J_ALWAYS, 0)]))
        await b.go(entry=0)
        words = [rng.getrandbits(32) for _ in range(6)] + [0x80000001, 0x00000001]
        feed, stalls = list(words), 0
        for _ in range(3000):
            m = b.model
            # First half: feed a word only once the CRC at the word boundary
            # is stalled on the empty TX. Second half: keep TX full, so the
            # CRC looks ahead at a word already waiting.
            first_half = len(feed) > len(words) // 2
            ready = (m.stalled and m.pc == 4) if first_half else True
            give = feed and not m.tx.full() and ready
            o = await b.step(txf=feed.pop(0) if give else None, rxf_pop=int(not m.rx.empty()))
            stalls += o["evt_txstall"] and m.last["pc"] == 4
            if len(b.rx_log) == len(words):
                break
        assert b.rx_log == [bin(w).count("1") & 1 for w in words], (out_dir, b.rx_log)
        assert stalls, "the CRC never stalled on an empty TX at a word boundary"


@cocotb.test()
async def test_crc_in_last_autopush(dut):
    """CRC source IN_LAST still sees the bit an IN shifted in when that IN
    autopushed (and cleared) the ISR."""
    start_clock(dut)
    rng = random.Random(9)
    for in_dir in (1, 0):
        b = SmBench(dut, cfg={"autopush": 1, "push_thresh": 8, "in_shiftdir": in_dir})
        await b.start(at(0, [
            pull(),                                          # 0: next byte
            set_(R.S_X, 0), set_(R.S_Y, 1), ext(R.E_CRCLD),
            set_(R.S_X, 7),
            out(R.O_Y, 1),                                   # 5
            in_(R.I_Y, 1),                                   # 8th bit autopushes
            crc(R.B_IN_LAST, 0),
            jmp(R.J_X_DEC, 5),
            ext(R.E_CRCRD), mov(R.M_ISR, R.MS_X), push(),
            jmp(R.J_ALWAYS, 0)]))
        await b.go(entry=0)
        data = [0x80, 0x01, 0xFF, 0x7F] + [rng.getrandbits(8) for _ in range(6)]
        feed = list(data)
        for _ in range(3000):
            m = b.model
            await b.step(txf=feed.pop(0) if feed and not m.tx.full() else None,
                         rxf_pop=int(not m.rx.empty()))
            if len(b.rx_log) == 2 * len(data):
                break
        parity = b.rx_log[1::2]
        assert parity == [bin(v).count("1") & 1 for v in data], (in_dir, parity)


# ---------------------------------------------------------------------------
# Faults
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_reserved_words_fault(dut):
    """Random reserved words fault with PC on the word, no side-set, nothing else changed."""
    start_clock(dut)
    rng = random.Random(11)
    b = SmBench(dut, cfg={"sideset_count": 1})
    prog = {}
    for a in range(512):
        while True:
            w = rng.getrandbits(32) if rng.random() < 0.5 else rng.getrandbits(16)
            if R.is_reserved(w):
                break
        prog[a] = w
    await b.start(prog)
    for _ in range(60):
        entry = rng.randrange(512)
        await b.go(entry=entry)
        o = await b.step()
        assert b.model.state == R.FAULTED and b.model.pc == entry
        assert o["ss_we"] == 0 and o["pw_we"] == 0
        assert int(dut.fault_cause.value) == R.FAULT_RESERVED
        b.enable = 0                     # register_map clears CTRL.ENABLE on a fault
        await b.run(2)
        await b.step(clear_fault=1)
        assert b.model.state == R.STOPPED


# ---------------------------------------------------------------------------
# EXT
# ---------------------------------------------------------------------------
def crc_ref(data, width, poly, init, refin, refout, xorout):
    reg = init
    top = 1 << (width - 1)
    for byte in data:
        for i in range(8):
            bit = (byte >> i) & 1 if refin else (byte >> (7 - i)) & 1
            if refin:
                fb = (reg & 1) ^ bit
                reg >>= 1
                if fb:
                    reg ^= int(f"{poly:0{width}b}"[::-1], 2)
            else:
                fb = ((reg & top) != 0) ^ bit
                reg = (reg << 1) & ((1 << width) - 1)
                if fb:
                    reg ^= poly
    if refin != refout:
        reg = int(f"{reg:0{width}b}"[::-1], 2)
    return reg ^ xorout


def crc_program(norm, nbytes):
    """CRC over nbytes from TX: word 0 is POLY, word 1 the initial CRC, then the bytes."""
    bsrc = R.B_OSR_MSB if norm else R.B_OSR_LSB
    return at(0, [
        pull(), mov(R.M_Y, R.MS_OSR),        # POLY
        pull(), mov(R.M_X, R.MS_OSR),        # initial CRC
        ext(R.E_CRCLD),
        set_(R.S_Y, nbytes - 1),
        pull(),                              # 6: next byte
        set_(R.S_X, 7),
        crc(bsrc, norm),                     # 8
        out(R.O_NULL, 1),
        jmp(R.J_X_DEC, 8),
        jmp(R.J_Y_DEC, 6),
        ext(R.E_CRCRD), mov(R.M_ISR, R.MS_X), push(),
        ext(R.E_FITRIG),
        jmp(R.J_ALWAYS, 16)])


@cocotb.test()
async def test_ext_crc_vectors(dut):
    """CRC-32, CRC-16/USB, CRC-8/MAXIM (reflected) and CRC-16/XMODEM, CRC-15/CAN (normal)."""
    start_clock(dut)
    data = b"123456789"
    cases = [
        # name, width, poly, init, refin/out, xorout, check
        ("CRC-32", 32, 0x04C11DB7, 0xFFFFFFFF, True, 0xFFFFFFFF, 0xCBF43926),
        ("CRC-16/USB", 16, 0x8005, 0xFFFF, True, 0xFFFF, 0xB4C8),
        ("CRC-8/MAXIM", 8, 0x31, 0x00, True, 0x00, 0xA1),
        ("CRC-16/XMODEM", 16, 0x1021, 0x0000, False, 0x0000, 0x31C3),
        ("CRC-15/CAN", 15, 0x4599, 0x0000, False, 0x0000, 0x059E),
    ]
    for name, w, poly, init, refl, xorout, check in cases:
        assert crc_ref(data, w, poly, init, refl, refl, xorout) == check, name
        norm = 0 if refl else 1
        if refl:
            hw_poly = int(f"{poly:0{w}b}"[::-1], 2)        # right-aligned, reflected
            hw_init = int(f"{init:0{w}b}"[::-1], 2)
        else:
            hw_poly = poly << (32 - w)                      # left-aligned
            hw_init = init << (32 - w)
        b = SmBench(dut, cfg={"out_shiftdir": 0 if norm else 1})
        await b.start(crc_program(norm, len(data)))
        await b.go(entry=0)
        feed = [hw_poly, hw_init] + [(c << 24) if norm else c for c in data]
        trig = 0
        for _ in range(800):
            o = await b.step(txf=feed.pop(0) if feed and not b.model.tx.full() else None)
            trig += o["fi_trig"]
            if trig:
                break
        assert trig == 1, f"{name}: FITRIG pulse"
        reg = b.model.rx.q[0]
        reg = reg & ((1 << w) - 1) if refl else reg >> (32 - w)
        assert reg ^ xorout == check, f"{name}: {reg ^ xorout:#x}, expected {check:#x}"


@cocotb.test()
async def test_ext_parity_all_bytes(dut):
    """Parity of each of the 256 bytes: reflected CRC with POLY = 1, CRC = 0."""
    start_clock(dut)
    b = SmBench(dut)
    await b.start(at(0, [
        set_(R.S_Y, 1),
        pull(),                              # 1: next byte
        set_(R.S_X, 0), ext(R.E_CRCLD),      # CRC = 0, POLY = 1
        set_(R.S_X, 7),
        crc(R.B_OSR_LSB, 0),                 # 5
        out(R.O_NULL, 1),
        jmp(R.J_X_DEC, 5),
        ext(R.E_CRCRD), mov(R.M_ISR, R.MS_X), push(),
        jmp(R.J_ALWAYS, 1)]))
    await b.go(entry=0)
    feed, got = list(range(256)), []
    for _ in range(256 * 40):
        m = b.model
        if not m.rx.empty():
            got.append(m.rx.q[0])
        await b.step(txf=feed.pop(0) if feed and not m.tx.full() else None,
                     rxf_pop=int(not m.rx.empty()))
        if len(got) == 256:
            break
    assert got == [bin(v).count("1") & 1 for v in range(256)]


# ---------------------------------------------------------------------------
# Random legal programs against the model
# ---------------------------------------------------------------------------
def rand_word(rng, xt_prob=0.15):
    while True:
        w = rng.getrandbits(16)
        op = w >> 13
        if rng.random() < xt_prob:
            dlyhi = rng.randrange(16) if rng.random() < 0.3 else 0
            pg = rng.randrange(16) if op == 0 else 0
            opx = rng.randrange(256) if op == 7 else 0
            w |= (opx << 24) | (pg << 20) | (dlyhi << 16)
        if not R.is_reserved(w):
            return w


def rand_cfg(rng):
    ss = rng.randrange(6)
    return {
        "entry_pc": rng.randrange(512), "clkdiv_int": rng.choice([1, 1, 1, 2, 3]),
        "clkdiv_frac": rng.choice([0, 0, rng.randrange(256)]),
        "wrap_bottom": rng.randrange(512), "wrap_top": rng.randrange(512),
        "jmp_pin": rng.randrange(8), "side_en": int(ss > 0 and rng.random() < 0.5),
        "side_pindir": rng.randrange(2), "status_sel": rng.randrange(2),
        "status_n": rng.randrange(16), "autopush": rng.randrange(2), "autopull": rng.randrange(2),
        "push_thresh": rng.randrange(32), "pull_thresh": rng.randrange(32),
        "in_shiftdir": rng.randrange(2), "out_shiftdir": rng.randrange(2),
        "fjoin_tx": int(rng.random() < 0.2), "fjoin_rx": int(rng.random() < 0.2),
        "out_base": rng.randrange(8), "out_count": rng.randrange(9),
        "set_base": rng.randrange(8), "set_count": rng.randrange(9),
        "idle_pc": rng.randrange(512),
        # Mostly every page; sometimes a random set, so the page guard fires.
        "pages": 0xFFFF if rng.random() < 0.7 else rng.getrandbits(16),
        "sideset_base": rng.randrange(8), "sideset_count": ss, "in_base": rng.randrange(8),
    }


async def random_run(dut, seed, cycles):
    rng = random.Random(seed)
    b = SmBench(dut, cfg=rand_cfg(rng), pin_en=rng.choice([0xFF, rng.getrandbits(8)]),
                park_en=rng.getrandbits(8), park_val=rng.getrandbits(8))
    await b.start({a: rand_word(rng) for a in range(512)})
    await b.go()
    faults = 0
    for _ in range(cycles):
        m = b.model
        kw = {"pins": rng.getrandbits(8)}
        if not m.tx.full() and rng.random() < 0.3:
            kw["txf"] = rand_word(rng, 0.0) | (rng.getrandbits(16) << 16) if rng.random() < 0.5 \
                else rng.getrandbits(32)
        if not m.rx.empty() and rng.random() < 0.3:
            kw["rxf_pop"] = 1
        r = rng.random()
        if m.state == R.FAULTED:
            faults += 1
            b.enable = 0                 # register_map clears CTRL.ENABLE on a fault
            kw["clear_fault"] = 1
        elif m.state == R.STOPPED and not b.enable and rng.random() < 0.05:
            b.enable = 1                 # CTRL {ENABLE}, usually with RESTART
            kw["restart"] = int(rng.random() < 0.8)
        elif r < 0.004:
            b.enable ^= 1
        elif r < 0.006:
            kw["restart"] = 1
        try:
            await b.step(**kw)
        except AssertionError:
            dut._log.error(f"seed {seed}, cfg {b.cfg}, pin_en {b.pin_en:#04x}")
            raise
    return faults


@cocotb.test(timeout_time=50, timeout_unit="ms")
async def test_random_programs(dut):
    """Random legal programs, configs, pins and FIFO traffic, matched every cycle."""
    start_clock(dut)
    faults = 0
    import os
    for seed in range(int(os.environ.get('SEEDS', '24'))):
        faults += await random_run(dut, 1000 + seed, 1500)
    dut._log.info(f"random programs: {faults} fault cycles seen")
