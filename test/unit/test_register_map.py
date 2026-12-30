"""Unit tests for register_map (src/register_map.sv), through unit/register_map_tb.sv.

Requests go straight into the host handshake (no SPI). Every response must
come 1 or 2 cycles after the request is accepted. Rules under test are the
register table, the refusal rules and the HOST_ERR causes in
docs/rtl-modules/register_map.md, plus the read rule chosen with the burst
look-ahead: a read only looks, and both its effects and its refusal are
applied at rd_commit.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

STOPPED, RUNNING, FAULTED = 0, 1, 3
SM, GL = 4, 7
# bank 4
STATUS, CLEAR, FDEBUG, TXF, RXF, DEBUG_PC = 0x00, 0x01, 0x02, 0x0A, 0x0B, 0x0C
# bank 7
ID, INFO, CTRL, PIN_EN, PINCFG, IRQ_EN, HOST_ERR = 0x00, 0x01, 0x02, 0x04, 0x05, 0x06, 0x07
IMEM_ADDR, IMEM_DATA, PAGE_STATUS, PARK = 0x08, 0x09, 0x0A, 0x0B
FI_CFG, FI_COUNT, FI_DELAY, FI_WIDTH, FI_CTRL = 0x10, 0x11, 0x12, 0x13, 0x14
# profile banks
ENTRY_PC, CLKDIV_INT, CLKDIV_FRAC, WRAP_BOTTOM, SHIFTCTRL = 0x2, 0x3, 0x4, 0x5, 0x6
PINCTRL, PINCTRL2, EXECCTRL2, WRAP_TOP, PAGES, IDLE_PC = 0x7, 0x8, 0x9, 0xA, 0xB, 0xC


class Rm:
    def __init__(self, dut):
        self.dut = dut

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        for n in ("req_valid", "req_write", "req_bank", "req_addr", "req_rsvd", "req_wdata",
                  "rd_commit", "partial_error", "sm_state", "sm_fault_cause", "sm_stalled",
                  "sm_idle", "sm_pc", "evt_txstall", "evt_rxstall", "sm_addr", "sm_pop",
                  "sm_push", "sm_wdata", "fi_state", "fi_busy"):
            getattr(d, n).value = 0
        d.rst_n.value = 0
        await ClockCycles(d.clk, 3)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        await FallingEdge(d.clk)

    async def req(self, write, bank, addr, data=0, rsvd=0):
        """One request; returns (rdata, error). Call with the clock low."""
        d = self.dut
        d.req_valid.value, d.req_write.value = 1, write
        d.req_bank.value, d.req_addr.value = bank, addr
        d.req_rsvd.value, d.req_wdata.value = rsvd, data
        # ready is sampled mid-cycle: the request is accepted on the next edge
        while True:
            ready = int(d.req_ready.value)
            await RisingEdge(d.clk)
            if ready:
                break
            await FallingEdge(d.clk)
        # now in cycle A + 1; the response must come in A + 1 or A + 2
        for n in (1, 2):
            await ReadOnly()
            if int(d.rsp_valid.value):
                r = (int(d.rsp_rdata.value), int(d.rsp_error.value))
                await FallingEdge(d.clk)
                d.req_valid.value = 0
                await FallingEdge(d.clk)   # let the edge that commits it pass
                return r
            await FallingEdge(d.clk)
            d.req_valid.value = 0
            await RisingEdge(d.clk)
        raise AssertionError("no response within 2 cycles of accept")

    async def commit(self):
        d = self.dut
        await ClockCycles(d.clk, 2)
        await FallingEdge(d.clk)
        d.rd_commit.value = 1
        await FallingEdge(d.clk)
        d.rd_commit.value = 0
        await FallingEdge(d.clk)

    async def write(self, bank, addr, data, rsvd=0):
        return (await self.req(1, bank, addr, data, rsvd))[1]

    async def read(self, bank, addr, commit=True, rsvd=0):
        r = await self.req(0, bank, addr, 0, rsvd)
        if commit:
            await self.commit()
        return r

    async def err(self):
        """(error, first cause), and clear HOST_ERR."""
        v, e = await self.read(GL, HOST_ERR)
        assert not e
        assert await self.write(GL, HOST_ERR, 1) == 0
        return v & 1, (v >> 4) & 15

    async def expect_err(self, cause):
        got = await self.err()
        assert got == (1 if cause else 0, cause), f"HOST_ERR {got}, expected cause {cause}"

    async def write32(self, bank, addr, word):
        e1 = await self.write(bank, addr, word >> 16)
        e2 = await self.write(bank, addr, word & 0xFFFF)
        return e1 | e2

    async def load_page(self, page, words):
        assert await self.write(GL, IMEM_ADDR, page * 32) == 0
        for w in words:
            assert await self.write32(GL, IMEM_DATA, w) == 0

    async def pulse(self, sig):
        await FallingEdge(self.dut.clk)
        getattr(self.dut, sig).value = 1
        await FallingEdge(self.dut.clk)
        getattr(self.dut, sig).value = 0


async def setup(dut):
    rm = Rm(dut)
    await rm.start()
    return rm


@cocotb.test()
async def test_ids_and_decode(dut):
    """ID, INFO; banks 5/6, header bits, unlisted addresses, 8-bit address check: cause 2."""
    rm = await setup(dut)
    assert await rm.read(GL, ID) == (0x5045, 0)
    assert await rm.read(GL, INFO) == (0x0441, 0)
    await rm.expect_err(0)
    for bank, addr, rsvd in ((5, 0, 0), (6, 2, 0), (GL, ID, 1), (GL, 0x03, 0), (SM, 0x03, 0),
                             (0, 0x00, 0), (0, 0x01, 0), (0, 0x0D, 0), (0, 0x12, 0), (2, 0xC2, 0)):
        assert (await rm.write(bank, addr, 0, rsvd)) == 1, (bank, addr, rsvd)
        await rm.expect_err(2)
        assert (await rm.read(bank, addr, rsvd=rsvd))[1] == 1
        await rm.expect_err(2)
    # write to a read-only register, read of a write-only register
    assert await rm.write(SM, STATUS, 0) == 1
    await rm.expect_err(2)
    assert (await rm.read(SM, CLEAR))[1] == 1
    await rm.expect_err(2)
    assert (await rm.read(SM, TXF))[1] == 1
    await rm.expect_err(2)
    assert await rm.write(SM, RXF, 0) == 1
    await rm.expect_err(2)


@cocotb.test()
async def test_read_refusal_recorded_at_commit(dut):
    """A refused read changes nothing until rd_commit; a look-ahead never committed leaves no trace."""
    rm = await setup(dut)
    v, e = await rm.read(5, 0, commit=False)
    assert e == 1
    await rm.expect_err(0)
    v, e = await rm.read(SM, RXF, commit=False)          # empty
    assert e == 1
    assert (await rm.read(SM, FDEBUG))[0] == 0, "no RXUNDER without a commit"
    await rm.expect_err(0)
    v, e = await rm.read(SM, RXF)                        # committed
    assert e == 1
    assert (await rm.read(SM, FDEBUG))[0] == 0x8, "RXUNDER"
    await rm.expect_err(4)


@cocotb.test()
async def test_host_err_first_cause(dut):
    """The first cause is kept until HOST_ERR is cleared; partial_error is cause 1."""
    rm = await setup(dut)
    await rm.pulse("partial_error")
    await rm.write(5, 0, 0)
    await rm.expect_err(1)
    await rm.write(GL, CTRL, 0x0100)                     # undefined bits
    await rm.write(5, 0, 0)
    await rm.expect_err(5)
    assert await rm.write(GL, HOST_ERR, 0x0003) == 1, "undefined HOST_ERR bits"
    await rm.expect_err(5)


@cocotb.test()
async def test_profile_access(dut):
    """Profile fields through the banks; range and undefined bits cause 5 (checked first); the
    active profile while RUNNING cause 3."""
    rm = await setup(dut)
    writes = {ENTRY_PC: 0x1A5, CLKDIV_INT: 0xBEEF, CLKDIV_FRAC: 0x7F, WRAP_BOTTOM: 0x100,
              SHIFTCTRL: 0xC3F5, PINCTRL: 0x0A45, PINCTRL2: 0x01EA, EXECCTRL2: 0x05FF,
              WRAP_TOP: 0x1FF, PAGES: 0x8001, IDLE_PC: 0x055}
    for bank in range(4):
        for a, v in writes.items():
            assert await rm.write(bank, a, v ^ bank) == 0, (bank, a)
    for a, v in writes.items():
        got = await rm.read(2, a)
        assert got == (v ^ 2, 0), (a, got)
    await rm.expect_err(0)
    bad = [(PINCTRL, 9 << 3), (PINCTRL, 9 << 10), (PINCTRL, 1 << 14), (PINCTRL2, 6 << 3),
           (PINCTRL2, 7 << 3), (PINCTRL2, 1 << 9), (ENTRY_PC, 0x200), (CLKDIV_FRAC, 0x100),
           (EXECCTRL2, 0x0800), (IDLE_PC, 0xFE00)]
    for a, v in bad:
        before = await rm.read(1, a)
        assert await rm.write(1, a, v) == 1, (a, v)
        await rm.expect_err(5)
        assert await rm.read(1, a) == before, "refused write changed the profile"
    assert await rm.write(1, PINCTRL, (8 << 3) | (8 << 10)) == 0, "counts of 8 are legal"
    assert await rm.write(1, PINCTRL2, 5 << 3) == 0, "SIDESET_COUNT 5 is legal"
    # active profile (0) while RUNNING
    dut.sm_state.value = RUNNING
    assert await rm.write(0, CLKDIV_INT, 7) == 1
    await rm.expect_err(3)
    assert await rm.write(1, CLKDIV_INT, 7) == 0, "other profiles stay writable"
    assert await rm.write(0, PINCTRL2, 7 << 3) == 1
    await rm.expect_err(5)
    dut.sm_state.value = STOPPED
    assert await rm.write(0, CLKDIV_INT, 7) == 0


@cocotb.test()
async def test_imem_load_and_read(dut):
    """IMEM_DATA pairs write words and auto-increment; LOADED after words 0 to 31 in order;
    reads look until committed; IMEM access refused while RUNNING or ENABLE set."""
    rm = await setup(dut)
    words = [(0xA5000000 | (i * 0x01010101)) & 0xFFFFFFFF for i in range(32)]
    await rm.load_page(3, words)
    assert (await rm.read(GL, PAGE_STATUS))[0] == 1 << 3
    assert (await rm.read(GL, IMEM_ADDR))[0] == 3 * 32 + 32
    assert await rm.write(GL, IMEM_ADDR, 3 * 32 + 5) == 0
    hi, e = await rm.read(GL, IMEM_DATA, commit=False)   # look only
    hi2, e = await rm.read(GL, IMEM_DATA)                # same word, now committed
    lo, e = await rm.read(GL, IMEM_DATA)
    assert (hi, hi2, lo) == (words[5] >> 16, words[5] >> 16, words[5] & 0xFFFF)
    hi, _ = await rm.read(GL, IMEM_DATA)
    lo, _ = await rm.read(GL, IMEM_DATA)
    assert (hi << 16) | lo == words[6], "advanced on the second commit"
    # SM side reads the same SRAM (fetch at the next PC)
    dut.sm_addr.value = 3 * 32 + 9
    await ClockCycles(dut.clk, 2)
    await ReadOnly()
    assert int(dut.sm_rdata.value) == words[9]
    await FallingEdge(dut.clk)
    # refused while RUNNING
    dut.sm_state.value = RUNNING
    assert await rm.write(GL, IMEM_DATA, 0) == 1
    await rm.expect_err(3)
    assert (await rm.read(GL, IMEM_DATA))[1] == 1
    await rm.expect_err(3)
    assert int(dut.imem_host_own.value) == 0
    dut.sm_state.value = STOPPED
    # a reload that stops part way leaves the page not LOADED
    await rm.load_page(3, words[:4])
    assert (await rm.read(GL, PAGE_STATUS))[0] == 0


@cocotb.test()
async def test_ctrl_enable_checks(dut):
    """ENABLE refused unless PAGES != 0, ENTRY_PC's page in PAGES and every page LOADED;
    RESTART loads PROFILE and checks that profile; a fault clears ENABLE."""
    rm = await setup(dut)
    assert await rm.write(GL, CTRL, 0x1) == 1, "page 0 not loaded"
    await rm.expect_err(3)
    await rm.load_page(0, list(range(32)))
    assert await rm.write(GL, CTRL, 0x1) == 0
    assert int(dut.sm_enable.value) == 1
    assert await rm.write(GL, CTRL, 0x0) == 0
    # profile 2: PAGES 0, then entry outside PAGES, then a page not loaded
    assert await rm.write(2, PAGES, 0) == 0
    assert await rm.write(GL, CTRL, 0x23) == 1
    await rm.expect_err(3)
    assert await rm.write(2, PAGES, 0x0001) == 0 and await rm.write(2, ENTRY_PC, 0x45) == 0
    assert await rm.write(GL, CTRL, 0x23) == 1
    await rm.expect_err(3)
    assert await rm.write(2, PAGES, 0x0005) == 0
    assert await rm.write(GL, CTRL, 0x23) == 1, "page 2 not loaded"
    await rm.expect_err(3)
    # without RESTART the check uses the active profile (0), so this is accepted
    assert await rm.write(GL, CTRL, 0x21) == 0
    assert int(dut.active_prof.value) == 0
    assert await rm.write(GL, CTRL, 0x20) == 0           # IMEM is refused while ENABLE is set
    await rm.load_page(2, list(range(32)))
    # RESTART: active_prof already holds the new profile in the RESTART cycle
    d = dut
    d.req_valid.value, d.req_write.value, d.req_bank.value = 1, 1, GL
    d.req_addr.value, d.req_rsvd.value, d.req_wdata.value = CTRL, 0, 0x23
    seen = None
    for _ in range(6):
        await RisingEdge(d.clk)
        await ReadOnly()
        if int(d.sm_restart_pulse.value):
            seen = (int(d.active_prof.value), int(d.sm_enable.value))
        await FallingEdge(d.clk)
        d.req_valid.value = 0
    assert seen == (2, 1), f"restart cycle: active_prof/enable {seen}"
    assert (await rm.read(GL, CTRL))[0] == 0x21
    assert (await rm.read(SM, STATUS))[0] >> 4 & 3 == 2
    # a fault clears ENABLE; CLEAR[0] only pulses clear_fault
    dut.sm_state.value = FAULTED
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    assert int(dut.sm_enable.value) == 0
    assert (await rm.read(GL, CTRL))[0] & 1 == 0
    assert await rm.write(SM, CLEAR, 0x1) == 0
    dut.sm_state.value = STOPPED
    assert int(dut.sm_enable.value) == 0


@cocotb.test()
@cocotb.parametrize(pop_on_lower=[False, True])
async def test_txf_full_word_refusal(dut, pop_on_lower):
    """Full is checked on the lower half; a pop on that edge cannot admit the write."""
    rm = await setup(dut)
    words = (0x11110001, 0x22220002, 0x33330003, 0x44440004)
    for word in words:
        assert await rm.write32(SM, TXF, word) == 0
    assert int(dut.tx_level.value) == 4
    assert await rm.write(SM, TXF, 0xAABB) == 0
    assert int(dut.tx_level.value) == 4
    assert (await rm.read(SM, FDEBUG))[0] == 0
    await rm.expect_err(0)

    if pop_on_lower:
        lower = cocotb.start_soon(rm.write(SM, TXF, 0xCCDD))
        await RisingEdge(dut.rsp_valid)
        await FallingEdge(dut.clk)
        dut.sm_pop.value = 1
        assert await lower == 1
        dut.sm_pop.value = 0
        assert int(dut.tx_level.value) == 3
    else:
        assert await rm.write(SM, TXF, 0xCCDD) == 1
        assert int(dut.tx_level.value) == 4
        assert int(dut.tx_head.value) == words[0]
        await rm.pulse("sm_pop")

    # Retry while both error flags are sticky and without resetting the pairing.
    assert await rm.write(SM, TXF, 0x1122) == 0
    assert int(dut.tx_level.value) == 3
    assert await rm.write(SM, TXF, 0x3344) == 0
    assert int(dut.tx_level.value) == 4
    await rm.expect_err(4)
    assert (await rm.read(SM, FDEBUG))[0] == 0x4
    for word in (*words[1:], 0x11223344):
        assert int(dut.tx_head.value) == word
        await rm.pulse("sm_pop")
    assert int(dut.tx_level.value) == 0


@cocotb.test()
async def test_txf_slot_opens_between_halves(dut):
    """A word beginning at full can enqueue if the SM frees a slot before the lower half."""
    rm = await setup(dut)
    words = (0x11110001, 0x22220002, 0x33330003, 0x44440004)
    for word in words:
        assert await rm.write32(SM, TXF, word) == 0
    assert int(dut.tx_level.value) == 4
    assert await rm.write(SM, TXF, 0xAABB) == 0
    await rm.pulse("sm_pop")
    assert int(dut.tx_level.value) == 3
    assert await rm.write(SM, TXF, 0xCCDD) == 0
    assert int(dut.tx_level.value) == 4
    await rm.expect_err(0)
    assert (await rm.read(SM, FDEBUG))[0] == 0
    for word in (*words[1:], 0xAABBCCDD):
        assert int(dut.tx_head.value) == word
        await rm.pulse("sm_pop")
    assert int(dut.tx_level.value) == 0


@cocotb.test()
@cocotb.parametrize(bank_addr_data=[(SM, CLEAR, 0x4), (GL, CTRL, 0x2)])
async def test_txf_pairing_reset(dut, bank_addr_data):
    """An accepted TX clear or restart discards a pending upper half and empties TX."""
    rm = await setup(dut)
    assert await rm.write32(SM, TXF, 0x11223344) == 0
    assert await rm.write(SM, TXF, 0xAABB) == 0
    assert int(dut.tx_level.value) == 1
    assert await rm.write(*bank_addr_data) == 0
    await FallingEdge(dut.clk)
    assert int(dut.tx_level.value) == 0
    assert await rm.write(SM, TXF, 0xCCDD) == 0
    assert int(dut.tx_level.value) == 0
    assert await rm.write(SM, TXF, 0xEEFF) == 0
    assert int(dut.tx_level.value) == 1
    assert int(dut.tx_head.value) == 0xCCDDEEFF
    await rm.expect_err(0)


@cocotb.test()
async def test_txf_rxf(dut):
    """HOST16 placement and full TXF, plus RXF pairing and empty cause 4."""
    rm = await setup(dut)
    # HOST16: one write per word; OUT_SHIFTDIR right -> [15:0], left -> [31:16]
    assert await rm.write(0, EXECCTRL2, 1 << 7) == 0
    assert await rm.write(SM, TXF, 0xABCD) == 0
    assert int(dut.tx_level.value) == 1
    assert int(dut.tx_head.value) == 0x0000ABCD
    assert await rm.write(0, SHIFTCTRL, 0x0004) == 0     # IN right, OUT left
    assert await rm.write(SM, TXF, 0x1234) == 0
    await rm.pulse("sm_pop")
    assert int(dut.tx_head.value) == 0x12340000
    for data in (0x2345, 0x3456, 0x4567):
        assert await rm.write(SM, TXF, data) == 0
    assert int(dut.tx_level.value) == 4
    assert await rm.write(SM, TXF, 0xDEAD) == 1
    await rm.expect_err(4)
    assert (await rm.read(SM, FDEBUG))[0] == 0x4
    # RXF: SM pushes, host reads. As from pio_sm, each word is presented in
    # the cycle after its push, and the FIFO writes it on the edge after that.
    dut.sm_push.value = 1                                  # push of 0xCAFEF00D
    await FallingEdge(dut.clk)
    dut.sm_wdata.value = 0xCAFEF00D                        # its word; push of 0x00010002
    await FallingEdge(dut.clk)
    dut.sm_push.value, dut.sm_wdata.value = 0, 0x00010002  # its word
    await FallingEdge(dut.clk)
    assert await rm.read(SM, RXF) == (0xCAFE, 0), "HOST16, IN right -> [31:16]"
    assert int(dut.rx_level.value) == 1, "popped on the commit"
    assert await rm.write(0, EXECCTRL2, 0) == 0          # HOST16 off
    hi = await rm.read(SM, RXF)
    lo = await rm.read(SM, RXF)
    assert (hi, lo) == ((0x0001, 0), (0x0002, 0)) and int(dut.rx_level.value) == 0
    assert (await rm.read(SM, RXF))[1] == 1
    await rm.expect_err(4)


@cocotb.test()
async def test_clear_and_fdebug(dut):
    """FDEBUG sticky flags; CLEAR pulses; FIFO clears refused while RUNNING; undefined bits."""
    rm = await setup(dut)
    await rm.pulse("evt_txstall")
    await rm.pulse("evt_rxstall")
    assert (await rm.read(SM, FDEBUG))[0] == 0x3
    assert await rm.write(SM, CLEAR, 0x2) == 0
    assert (await rm.read(SM, FDEBUG))[0] == 0
    assert await rm.write32(SM, TXF, 1) == 0
    assert await rm.write(SM, TXF, 0xABCD) == 0
    dut.sm_state.value = RUNNING
    assert await rm.write(SM, CLEAR, 0x4) == 1
    await rm.expect_err(3)
    assert int(dut.tx_level.value) == 1
    assert await rm.write(SM, TXF, 0x1234) == 0
    assert int(dut.tx_level.value) == 2
    await rm.pulse("sm_pop")
    assert int(dut.tx_head.value) == 0xABCD1234
    dut.sm_state.value = STOPPED
    assert await rm.write(SM, CLEAR, 0x4) == 0
    await FallingEdge(dut.clk)
    assert int(dut.tx_level.value) == 0
    assert await rm.write(SM, CLEAR, 0x10) == 1
    await rm.expect_err(5)


@cocotb.test()
async def test_status_and_debug_pc(dut):
    """STATUS packs state, stalled, IDLE, active profile, fault cause and FIFO levels."""
    rm = await setup(dut)
    dut.sm_state.value, dut.sm_stalled.value, dut.sm_idle.value = FAULTED, 1, 1
    dut.sm_fault_cause.value, dut.sm_pc.value = 2, 0x1A7
    await rm.write32(SM, TXF, 5)
    v = (await rm.read(SM, STATUS))[0]
    assert v == (0 << 12) | (1 << 8) | (2 << 6) | (0 << 4) | (1 << 3) | (1 << 2) | 3, hex(v)
    assert (await rm.read(SM, DEBUG_PC))[0] == 0x1A7


@cocotb.test()
async def test_pins_and_injector(dut):
    """PIN_EN/PINCFG/PARK refused while RUNNING (PIN_EN, PINCFG also while fi_busy);
    FI registers pack into fi_cfg and are refused while busy; FI_CTRL arm checks."""
    rm = await setup(dut)
    assert await rm.write(GL, PIN_EN, 0x3C) == 0
    assert await rm.write(GL, PINCFG, 0x8110) == 0
    assert await rm.write(GL, PARK, 0xA55A) == 0
    assert (int(dut.pin_en.value), int(dut.od_mask.value), int(dut.sync_bypass.value)) == (0x3C, 0x10, 0x81)
    assert (int(dut.park_en.value), int(dut.park_val.value)) == (0x5A, 0xA5)
    assert await rm.write(GL, PIN_EN, 0x100) == 1
    await rm.expect_err(5)
    dut.sm_state.value = RUNNING
    for a in (PIN_EN, PINCFG, PARK):
        assert await rm.write(GL, a, 0) == 1
        await rm.expect_err(3)
    dut.sm_state.value = STOPPED
    dut.fi_busy.value = 1
    for a in (PIN_EN, PINCFG, FI_CFG, FI_COUNT, FI_DELAY, FI_WIDTH):
        assert await rm.write(GL, a, 0) == 1, a
        await rm.expect_err(3)
    assert await rm.write(GL, PARK, 0) == 0, "PARK is not blocked by the injector"
    dut.fi_busy.value = 0
    # FI fields
    assert await rm.write(GL, FI_CFG, (1 << 9) | (2 << 7) | (1 << 6) | (6 << 3) | 4) == 0
    assert await rm.write(GL, FI_COUNT, 3) == 0
    assert await rm.write(GL, FI_DELAY, 0x1234) == 0
    assert await rm.write(GL, FI_WIDTH, 0) == 0
    cfg = int(dut.fi_cfg.value)
    assert cfg == (1 << 57) | (4 << 54) | (6 << 51) | (1 << 50) | (2 << 48) | (3 << 32) | (0x1234 << 16)
    # arm checks (PIN_EN is 0x3C): WIDTH 0; target pin 1 not in PIN_EN; SM FAULTED
    assert await rm.write(GL, FI_CTRL, 1) == 1
    await rm.expect_err(3)
    assert await rm.write(GL, FI_WIDTH, 5) == 0
    assert await rm.write(GL, FI_CFG, 1) == 0             # target pin 1, not in PIN_EN
    assert await rm.write(GL, FI_CTRL, 1) == 1
    await rm.expect_err(3)
    assert await rm.write(GL, FI_CFG, 3) == 0             # target pin 3
    dut.sm_state.value = FAULTED
    assert await rm.write(GL, FI_CTRL, 1) == 1
    await rm.expect_err(3)
    dut.sm_state.value = STOPPED
    pulses = []

    async def watch():
        for _ in range(8):
            await RisingEdge(dut.clk)
            await ReadOnly()
            pulses.append((int(dut.fi_arm_pulse.value), int(dut.fi_cancel_pulse.value)))
        await FallingEdge(dut.clk)
    w = cocotb.start_soon(watch())
    assert await rm.write(GL, FI_CTRL, 1) == 0
    await w
    assert (1, 0) in pulses
    pulses.clear()
    w = cocotb.start_soon(watch())
    assert await rm.write(GL, FI_CTRL, 3) == 0, "arm with cancel: no arm checks"
    await w
    assert (0, 1) in pulses and (1, 0) not in pulses and (1, 1) not in pulses
    dut.fi_state.value = 2
    assert (await rm.read(GL, FI_CTRL))[0] == 2


@cocotb.test()
async def test_irq(dut):
    """IRQ is high while any enabled condition holds."""
    rm = await setup(dut)
    await FallingEdge(dut.clk)
    assert int(dut.irq.value) == 0
    assert await rm.write(GL, IRQ_EN, 1 << 4) == 0       # TX not full
    assert int(dut.irq.value) == 1
    assert await rm.write(GL, IRQ_EN, 1 << 0) == 0       # RX not empty
    assert int(dut.irq.value) == 0
    dut.sm_push.value, dut.sm_wdata.value = 1, 7
    await FallingEdge(dut.clk)
    dut.sm_push.value = 0
    assert int(dut.irq.value) == 1
    assert await rm.write(GL, IRQ_EN, 1 << 9) == 0       # HOST_ERR
    assert int(dut.irq.value) == 0
    await rm.write(5, 0, 0)
    assert int(dut.irq.value) == 1
    await rm.err()
    assert await rm.write(GL, IRQ_EN, (1 << 8) | (1 << 10)) == 0
    dut.sm_idle.value = 1
    await FallingEdge(dut.clk)
    assert int(dut.irq.value) == 1
    dut.sm_idle.value, dut.sm_state.value = 0, FAULTED
    await FallingEdge(dut.clk)
    assert int(dut.irq.value) == 1
    assert await rm.write(GL, IRQ_EN, 0x0800) == 1, "undefined IRQ_EN bits"
