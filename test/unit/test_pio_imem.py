# Unit tests for pio_imem (src/pio_imem.sv) with IHP's behavioral model of
# RM_IHPSG13_1P_512x32_c2_bm_bist. Spec: docs/rtl-modules/pio_imem.md.
#
# Timing convention: inputs are driven at the falling edge of a cycle; the
# memory registers them on the rising edge that ends it, and the read word is
# checked just after that edge.

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

PERIOD_NS = 10
PULSES = ("host_we", "host_re", "load_abort")


class Imem:
    """Drives pio_imem one cycle at a time and keeps a reference copy."""

    def __init__(self, dut):
        self.dut = dut
        self.mem = {}

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, PERIOD_NS, unit="ns").start())
        d.rst_n.value = 0
        d.sm_addr.value = 0
        d.host_own.value = 1
        d.host_addr.value = 0
        d.host_wdata.value = 0
        for p in PULSES:
            getattr(d, p).value = 0
        await ClockCycles(d.clk, 3)
        await FallingEdge(d.clk)
        d.rst_n.value = 1

    async def cycle(self, sm_addr=None, **drive):
        """One cycle: drive inputs now (falling edge), return after the rising edge."""
        d = self.dut
        if sm_addr is not None:
            d.sm_addr.value = sm_addr
        for p in PULSES:
            getattr(d, p).value = drive.pop(p, 0)
        for k, v in drive.items():
            getattr(d, k).value = v
        await RisingEdge(d.clk)
        await ReadOnly()
        result = (int(d.sm_rdata.value) if d.sm_rdata.value.is_resolvable else None,
                  int(d.host_rdata.value) if d.host_rdata.value.is_resolvable else None)
        await FallingEdge(d.clk)
        return result

    async def write(self, addr, word, own=1):
        if own:
            self.mem[addr] = word
        return await self.cycle(host_we=1, host_addr=addr, host_wdata=word, host_own=own)

    async def read(self, addr):
        _, host = await self.cycle(host_re=1, host_addr=addr)
        return host

    def loaded(self):
        return int(self.dut.loaded.value)


async def new_imem(dut):
    m = Imem(dut)
    await m.start()
    return m


@cocotb.test()
async def test_host_write_then_sm_reads(dut):
    """Fill all 512 words, then a random SM address stream reads them back."""
    m = await new_imem(dut)
    rng = random.Random(1)
    for a in range(512):
        await m.write(a, rng.getrandbits(32))
    dut.host_own.value = 0                      # SM running
    for n in range(1000):
        a = rng.randrange(512)
        sm, _ = await m.cycle(sm_addr=a)
        assert sm == m.mem[a], f"step {n}: sm_rdata for 0x{a:03X} = {sm}, expected {m.mem[a]:#010x}"


@cocotb.test()
async def test_host_read(dut):
    """host_rdata holds the word only in the cycle after host_re; the SM
    re-read replaces it on the next edge."""
    m = await new_imem(dut)
    await m.write(5, 0x11111111)
    await m.write(9, 0x99999999)
    await m.cycle(sm_addr=5)                    # SM sits at PC 5 (stopped)
    host = await m.read(9)
    assert host == 0x99999999
    sm, host = await m.cycle()
    assert sm == 0x11111111 and host == 0x11111111, "SM re-read did not replace host data"


@cocotb.test()
async def test_no_write_through(dut):
    """A host write does not change the read data; the next cycle re-reads PC."""
    m = await new_imem(dut)
    await m.write(3, 0xAAAA0003)
    sm, _ = await m.cycle(sm_addr=3)
    assert sm == 0xAAAA0003
    sm, _ = await m.write(7, 0x77777777)
    assert sm == 0xAAAA0003, "write cycle changed the read data"
    sm, _ = await m.cycle()
    assert sm == 0xAAAA0003


@cocotb.test()
async def test_resume_after_host_read(dut):
    """Resume right after a host read of another address: the first
    instruction is the word at PC."""
    m = await new_imem(dut)
    await m.write(20, 0x00002020)
    await m.write(40, 0x00004040)
    pc = 20
    await m.cycle(sm_addr=pc)
    await m.read(40)                            # last host access before resume
    sm, _ = await m.cycle(sm_addr=pc)           # resume edge: SM presents pc
    assert sm == 0x00002020, f"first instruction {sm:#x}, expected the word at PC"


@cocotb.test()
async def test_restart_into_other_profile(dut):
    """RESTART presents the new profile's ENTRY_PC on the edge that applies it."""
    m = await new_imem(dut)
    await m.write(0x010, 0x0000AAAA)            # old profile's PC
    await m.write(0x1E0, 0x0000BBBB)            # new profile's ENTRY_PC (page 15)
    await m.cycle(sm_addr=0x010)
    await m.read(0x010)
    sm, _ = await m.cycle(sm_addr=0x1E0)        # restart edge
    assert sm == 0x0000BBBB, f"first instruction {sm:#x}, expected the word at ENTRY_PC"


@cocotb.test()
async def test_resume_after_host_write_to_pc(dut):
    """Resume right after the host rewrote the word at PC: the new word runs."""
    m = await new_imem(dut)
    await m.write(12, 0x0000_0001)
    await m.cycle(sm_addr=12)
    await m.write(12, 0x0000_0002)
    sm, _ = await m.cycle(sm_addr=12)           # resume edge
    assert sm == 0x0000_0002, f"first instruction {sm:#x}, expected the rewritten word"


@cocotb.test()
async def test_host_access_needs_host_own(dut):
    """Without host_own the port stays with the SM and a write is dropped."""
    m = await new_imem(dut)
    await m.write(30, 0x30303030)
    dut.host_own.value = 0
    await m.write(30, 0xDEADBEEF, own=0)
    await m.cycle(sm_addr=30)
    sm, _ = await m.cycle(sm_addr=30)
    assert sm == 0x30303030, "write without host_own reached the SRAM"
    assert m.loaded() == 0


async def load_page(m, page, order=range(32), abort_at=None):
    for w in order:
        await m.write(page * 32 + w, (page << 8) | w,)
        if abort_at == w:
            await m.cycle(load_abort=1)


@cocotb.test()
async def test_loaded_full_page(dut):
    m = await new_imem(dut)
    assert m.loaded() == 0
    await load_page(m, 3)
    assert m.loaded() == 1 << 3
    await load_page(m, 15)
    assert m.loaded() == (1 << 3) | (1 << 15)


@cocotb.test()
async def test_loaded_needs_every_word_in_order(dut):
    m = await new_imem(dut)
    await load_page(m, 1, order=range(31))                          # missing word 31
    await load_page(m, 2, order=[w for w in range(32) if w != 17])  # skips word 17
    await load_page(m, 4, order=list(range(16)) + [17, 16] + list(range(18, 32)))  # swapped
    await m.write(5 * 32 + 31, 0)                                    # word 31 alone
    assert m.loaded() == 0, f"loaded = {m.loaded():#06x}"


@cocotb.test()
async def test_loaded_abort_and_restart(dut):
    m = await new_imem(dut)
    await load_page(m, 6, abort_at=10)          # abort mid-load, then keep writing
    assert m.loaded() == 0, "aborted load still set LOADED"
    await load_page(m, 6)                       # a fresh load from word 0 works
    assert m.loaded() == 1 << 6


@cocotb.test()
async def test_loaded_word0_restarts_load(dut):
    """Writing word 0 again mid-load starts over; switching pages ends a load."""
    m = await new_imem(dut)
    await load_page(m, 7, order=range(12))
    await load_page(m, 7)                       # starts again at word 0
    assert m.loaded() == 1 << 7
    await load_page(m, 8, order=range(16))
    await m.write(9 * 32 + 0, 0)                # word 0 of page 9 starts a new load
    await load_page(m, 8, order=range(16, 32))  # page 8 continues out of order now
    assert m.loaded() == 1 << 7, "page 8 set LOADED after its load was cut"


@cocotb.test()
async def test_loaded_cleared_by_reload_or_reset(dut):
    """A patch to another word keeps LOADED; a reload from word 0 clears it
    until it completes; reset clears everything."""
    m = await new_imem(dut)
    await load_page(m, 0)
    await load_page(m, 2)
    await m.write(5, 0)                         # patch one word of page 0
    await m.cycle(load_abort=1)
    assert m.loaded() == 0b101
    await load_page(m, 2, order=range(10))      # reload of page 2 stops part way
    await m.cycle(load_abort=1)
    assert m.loaded() == 0b001, "a cut reload left the page marked LOADED"
    await load_page(m, 2)
    assert m.loaded() == 0b101
    dut.rst_n.value = 0
    await m.cycle()
    dut.rst_n.value = 1
    await m.cycle()
    assert m.loaded() == 0
