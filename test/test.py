# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0
"""End-to-end tests of tt_um_pio_engine through the real host pins.

Everything goes through the SPI host link on ui_in[2:0] / uo_out[0]
(mode 0, SCK = clk / 12): programs are loaded into the SRAM with IMEM_DATA,
profiles are written field by field, CTRL starts and switches them, TXF
and RXF carry the data. tb.v models the board: pull-ups on undriven pins
and a MOSI -> MISO loopback for SPI. Runs unchanged on the gate-level
netlist (GATES=yes): it only touches top-level ports and tb.v.

Programs (assembled with the encoders in unit/sm_ref.py):
  page 1, profile 0: UART TX 8N1, side-set start/stop, 8 SM cycles per bit
  page 2, profile 1: SPI CPHA 0 controller, SCK on side-set, autopull and
                     autopush at 8 bits, MSB first
  page 3, profile 2: an I2C-like byte write (SDA open-drain, SCL on side-set)
                     that samples the ACK bit after a FITRIG
"""

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "unit"))
import sm_ref as R  # noqa: E402
from sm_ref import in_, jmp, mov, out, pull, push, set_  # noqa: E402
from spi_host import SpiHost  # noqa: E402

# register banks and addresses (docs/rtl-modules/register_map.md)
SM, GL = 4, 7
STATUS, CLEAR, FDEBUG, TXF, RXF = 0x00, 0x01, 0x02, 0x0A, 0x0B
ID, INFO, CTRL, PIN_EN, PINCFG, HOST_ERR = 0x00, 0x01, 0x02, 0x04, 0x05, 0x07
IMEM_ADDR, IMEM_DATA, PAGE_STATUS, PARK = 0x08, 0x09, 0x0A, 0x0B
FI_CFG, FI_COUNT, FI_DELAY, FI_WIDTH, FI_CTRL = 0x10, 0x11, 0x12, 0x13, 0x14

UART_PIN, SCK_PIN, MOSI_PIN, MISO_PIN, SDA_PIN, SCL_PIN = 0, 1, 2, 3, 4, 5
UART_DIV = 4                     # 8 SM cycles per bit -> 32 clk per bit
BIT = 8 * UART_DIV


def nop(dss=0):
    return mov(R.M_Y, R.MS_Y, dss=dss)


def page(words):
    assert len(words) <= 32
    return words + [0] * (32 - len(words))


# UART TX (pico-examples uart_tx with .side_set 1 opt): side_en, 2 side-set
# bits (enable + data), 3 delay bits.
def ss_opt(v, delay):
    return 0x10 | (v << 3) | delay


UART_PROG = page([
    pull(dss=ss_opt(1, 7)),            # 32: idle point, stop bit high
    set_(R.S_X, 7, dss=ss_opt(0, 7)),  # 33: start bit
    out(R.O_PINS, 1),                  # 34: data bit
    jmp(R.J_X_DEC, 2, dss=6),          # 35: 8 cycles per bit
])

# SPI CPHA 0 (pico-examples spi_cpha0, .side_set 1): 1 side-set bit, 4 delay bits.
SPI_PROG = page([
    out(R.O_PINS, 1, dss=0x00 | 1),    # 64: MOSI, SCK low
    in_(R.I_PINS, 1, dss=0x10 | 1),    # 65: sample MISO, SCK high
])

# I2C-like byte write and ACK sample (.side_set 1 = SCL).
I2C_PROG = page([
    pull(dss=0x10),                    # 96: idle, SCL high
    set_(R.S_X, 7, dss=0x00),          # 97
    out(R.O_PINS, 1, dss=0x00 | 1),    # 98: SDA = bit (open-drain), SCL low
    nop(dss=0x10 | 1),                 # 99: SCL high
    jmp(R.J_X_DEC, 2, dss=0x00),       # 100
    set_(R.S_PINS, 1, dss=0x00 | 1),   # 101: release SDA for the ACK
    R.ext(R.E_FITRIG, dss=0x00),       # 102: trigger point for the injector
    nop(dss=0x10 | 1),                 # 103: SCL high
    in_(R.I_PINS, 1, dss=0x10),        # 104: sample SDA = ACK
    push(dss=0x10),                    # 105
    jmp(R.J_ALWAYS, 0, dss=0x10),      # 106: back to 96
])


class Chip:
    def __init__(self, dut):
        self.dut = dut
        self.ui = 0b100                 # CS_n idle high
        self.spi = SpiHost(dut.clk, lambda v: self._bit(0, v), lambda v: self._bit(1, v),
                           lambda v: self._bit(2, v), lambda: int(dut.uo_out.value) & 1)

    def _bit(self, n, v):
        self.ui = (self.ui & ~(1 << n)) | (v << n)
        self.dut.ui_in.value = self.ui

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.ena.value = 1
        d.ui_in.value = self.ui
        d.ext_en.value, d.ext_val.value = 0, 0
        d.loop_en.value, d.loop_src.value, d.loop_dst.value = 0, MOSI_PIN, MISO_PIN
        d.rst_n.value = 0
        await ClockCycles(d.clk, 10)
        d.rst_n.value = 1
        await ClockCycles(d.clk, 10)

    async def wr(self, bank, addr, *words):
        await self.spi.write(bank, addr, list(words))

    async def rd(self, bank, addr, n=1):
        got = await self.spi.read(bank, addr, n)
        return got if n > 1 else got[0]

    async def host_err(self):
        v = await self.rd(GL, HOST_ERR)
        return (v & 1, (v >> 4) & 15)

    async def expect_ok(self, what):
        e = await self.host_err()
        assert e == (0, 0), f"{what}: HOST_ERR {e}"

    async def load(self, pg, words):
        await self.wr(GL, IMEM_ADDR, pg * 32)
        halves = []
        for w in words:
            halves += [w >> 16, w & 0xFFFF]
        await self.wr(GL, IMEM_DATA, *halves)

    async def profile(self, p, **f):
        regs = {
            0x2: f.get("entry_pc", 0), 0x3: f.get("clkdiv_int", 1), 0x4: f.get("clkdiv_frac", 0),
            0x5: f.get("wrap_bottom", 0), 0xA: f.get("wrap_top", 511),
            0xB: f.get("pages", 1), 0xC: f.get("idle_pc", 0),
            0x6: (f.get("autopush", 0) | f.get("autopull", 0) << 1 | f.get("in_right", 1) << 2 |
                  f.get("out_right", 1) << 3 | f.get("push_thresh", 0) << 4 |
                  f.get("pull_thresh", 0) << 9),
            0x7: (f.get("out_base", 0) | f.get("out_count", 0) << 3 | f.get("set_base", 0) << 7 |
                  f.get("set_count", 0) << 10),
            0x8: f.get("ss_base", 0) | f.get("ss_count", 0) << 3 | f.get("in_base", 0) << 6,
            0x9: f.get("side_en", 0) | f.get("host16", 0) << 7 | f.get("jmp_pin", 0) << 8,
        }
        for a, v in regs.items():
            await self.wr(p, a, v)

    async def ctrl(self, enable=1, restart=1, prof=0):
        await self.wr(GL, CTRL, enable | restart << 1 | prof << 4)

    async def pins(self, n):
        """Record (oe, out) of every uio pin for n clk cycles."""
        rec = []
        for _ in range(n):
            await RisingEdge(self.dut.clk)
            await ReadOnly()
            rec.append((int(self.dut.uio_oe.value), int(self.dut.uio_out.value)))
        await FallingEdge(self.dut.clk)
        return rec


def uart_decode(rec, pin, bit):
    """Bytes of 8N1 frames on `pin` (idle high, released counts as high)."""
    level = [((out >> pin) & 1) if (oe >> pin) & 1 else 1 for oe, out in rec]
    out_bytes, i = [], 1
    while i < len(level):
        if level[i - 1] == 1 and level[i] == 0:
            mid = i + bit // 2
            if mid + 9 * bit >= len(level):
                break
            assert level[mid] == 0, "start bit"
            b = sum(level[mid + (k + 1) * bit] << k for k in range(8))
            assert level[mid + 9 * bit] == 1, "stop bit"
            out_bytes.append(b)
            i = mid + 9 * bit
        i += 1
    return out_bytes


async def bring_up(dut):
    chip = Chip(dut)
    await chip.start()
    assert await chip.rd(GL, ID) == 0x5045
    assert await chip.rd(GL, INFO) == 0x0441
    await chip.wr(GL, PIN_EN, 0x3F)
    await chip.wr(GL, PINCFG, 1 << SDA_PIN)                     # SDA open-drain
    park_en = (1 << UART_PIN) | (1 << SCK_PIN) | (1 << MOSI_PIN) | (1 << SDA_PIN) | (1 << SCL_PIN)
    park_val = (1 << UART_PIN) | (1 << SDA_PIN) | (1 << SCL_PIN)
    await chip.wr(GL, PARK, park_val << 8 | park_en)
    await chip.load(1, UART_PROG)
    await chip.load(2, SPI_PROG)
    await chip.load(3, I2C_PROG)
    assert await chip.rd(GL, PAGE_STATUS) == 0b1110
    await chip.profile(0, entry_pc=32, idle_pc=32, wrap_bottom=32, wrap_top=35, pages=1 << 1,
                       clkdiv_int=UART_DIV, out_base=UART_PIN, out_count=1, ss_base=UART_PIN,
                       ss_count=2, side_en=1, host16=1)
    await chip.profile(1, entry_pc=64, idle_pc=64, wrap_bottom=64, wrap_top=65, pages=1 << 2,
                       clkdiv_int=2, autopull=1, autopush=1, pull_thresh=8, push_thresh=8,
                       in_right=0, out_right=0, out_base=MOSI_PIN, out_count=1,
                       ss_base=SCK_PIN, ss_count=1, in_base=MISO_PIN, host16=1)
    await chip.profile(2, entry_pc=96, idle_pc=96, wrap_bottom=96, wrap_top=511, pages=1 << 3,
                       clkdiv_int=4, in_right=0, out_right=0, out_base=SDA_PIN, out_count=1,
                       set_base=SDA_PIN, set_count=1, in_base=SDA_PIN, ss_base=SCL_PIN,
                       ss_count=1, host16=1)
    await chip.expect_ok("configuration")
    return chip


@cocotb.test()
async def test_uart_tx(dut):
    """UART TX: bytes written to TXF come out 8N1 on uio[0]; the line idles high (park)."""
    chip = await bring_up(dut)
    rec = await chip.pins(20)
    assert all((oe & 1) and (o & 1) for oe, o in rec), "stopped: TX shows its park level"
    await chip.ctrl(prof=0)
    await chip.expect_ok("CTRL")
    assert (int(dut.uo_out.value) >> 5) & 1 == 1, "uo_out[5] RUNNING"
    st = await chip.rd(SM, STATUS)
    assert st & 3 == 1 and (st >> 3) & 1 == 1, f"running and IDLE at the pull: {st:#06x}"
    data = [0x55, 0xA3, 0x00, 0xFF]
    recorder = cocotb.start_soon(chip.pins(len(data) * 10 * BIT + 40 * BIT))
    await chip.wr(SM, TXF, *data)          # the first byte starts during this frame
    rec = await recorder
    assert uart_decode(rec, UART_PIN, BIT) == data
    await chip.expect_ok("TXF")


@cocotb.test()
async def test_spi_loopback_and_switch(dut):
    """Switch from UART to SPI with one CTRL write; bytes loop MOSI -> MISO back into RXF."""
    chip = await bring_up(dut)
    dut.loop_en.value = 1
    await chip.ctrl(prof=0)
    await chip.ctrl(prof=1)                     # RESTART into profile 1 (flushes FIFOs)
    await chip.expect_ok("CTRL")
    assert (await chip.rd(SM, STATUS) >> 4) & 3 == 1
    data = [0x3C, 0x81, 0xFF, 0x00]
    recorder = cocotb.start_soon(chip.pins(1200))
    await chip.wr(SM, TXF, *[b << 8 for b in data])   # HOST16, OUT left: byte in [31:24]
    rec = await recorder
    sck = [(o >> SCK_PIN) & 1 for _, o in rec]
    assert sum(1 for i in range(1, len(sck)) if sck[i] and not sck[i - 1]) == 8 * len(data), \
        "one SCK pulse per bit"
    got = await chip.rd(SM, RXF, n=len(data))
    assert [g & 0xFF for g in got] == data, [hex(g) for g in got]
    await chip.expect_ok("RXF burst")
    # the burst's look-ahead past the last word left no error and no RXUNDER
    assert await chip.rd(SM, FDEBUG) & 0x8 == 0


@cocotb.test()
async def test_injector_flips_uart_bit(dut):
    """Fault injector: count the start bit's falling edge, wait to data bit 3, invert it."""
    chip = await bring_up(dut)
    await chip.ctrl(prof=0)
    k = 3
    await chip.wr(GL, FI_CFG, (3 << 7) | (0 << 6) | (UART_PIN << 3) | UART_PIN)  # invert, falling
    await chip.wr(GL, FI_COUNT, 1)
    await chip.wr(GL, FI_DELAY, (1 + k) * BIT - 3)    # our own edge: pads hit DELAY + 3 later
    await chip.wr(GL, FI_WIDTH, BIT)
    await chip.wr(GL, FI_CTRL, 1)
    await chip.expect_ok("arm")
    assert await chip.rd(GL, FI_CTRL) == 1, "armed"
    await chip.wr(SM, TXF, 0x5A)
    rec = await chip.pins(12 * BIT)
    assert uart_decode(rec, UART_PIN, BIT) == [0x5A ^ (1 << k)]
    assert await chip.rd(GL, FI_CTRL) == 3, "done"
    await chip.wr(SM, TXF, 0x5A)
    rec = await chip.pins(12 * BIT)
    assert uart_decode(rec, UART_PIN, BIT) == [0x5A], "one shot: the next byte is clean"


@cocotb.test()
async def test_injector_fakes_i2c_ack(dut):
    """FITRIG trigger: the injector pulls SDA low through the ACK clock; the program reads ACK."""
    chip = await bring_up(dut)
    await chip.ctrl(prof=2)
    await chip.expect_ok("CTRL")
    await chip.wr(SM, TXF, 0xA5 << 8)
    await ClockCycles(dut.clk, 600)
    assert await chip.rd(SM, RXF) & 1 == 1, "no device: SDA pulled up, NACK"
    await chip.wr(GL, FI_CFG, (1 << 9) | (0 << 7) | SDA_PIN)    # FITRIG, drive low
    await chip.wr(GL, FI_COUNT, 1)
    await chip.wr(GL, FI_DELAY, 0)
    await chip.wr(GL, FI_WIDTH, 40)
    await chip.wr(GL, FI_CTRL, 1)
    await chip.expect_ok("arm")
    await chip.wr(SM, TXF, 0xA5 << 8)
    await ClockCycles(dut.clk, 600)
    assert await chip.rd(SM, RXF) & 1 == 0, "injector held SDA low: ACK"
    assert await chip.rd(GL, FI_CTRL) == 3


@cocotb.test()
async def test_host_refusals_end_to_end(dut):
    """Refusals through the real link: IMEM while running, bank 5, ENABLE on an unloaded page."""
    chip = await bring_up(dut)
    await chip.wr(5, 0x00, 0)
    assert await chip.host_err() == (1, 2)
    await chip.wr(GL, HOST_ERR, 1)
    await chip.ctrl(prof=0)
    await chip.wr(GL, IMEM_DATA, 0, 0)
    assert await chip.host_err() == (1, 3)
    await chip.wr(GL, HOST_ERR, 1)
    await chip.wr(GL, CTRL, 0)                  # stop
    await chip.wr(3, 0x0B, 1 << 9)              # profile 3 uses page 9, never loaded
    await chip.wr(3, 0x02, 9 * 32)
    await chip.ctrl(prof=3)
    assert await chip.host_err() == (1, 3)
    assert (await chip.rd(SM, STATUS)) & 3 == 0, "still stopped"
