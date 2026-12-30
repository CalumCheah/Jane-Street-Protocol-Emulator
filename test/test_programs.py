"""The ported pico-examples programs end to end, through the real chip pins.

The host side is programs/host_driver.py (the RP2350 driver logic) talking
over the SPI host link on ui_in[2:0] / uo_out[0]. The image is the one
programs/loader.py builds from programs/*.pio. Devices from
unit/protocol_models.py sit on the uio pins through tb.v (pull-ups, wired-AND
for open-drain) and judge each protocol as a real device would. Every cycle
the monitor also checks that no open-drain pin is ever driven high.

One board, all four protocols resident, one profile each:
  uio0 UART TX   uio1 UART RX   uio2 SCK   uio3 CSn   uio4 MOSI   uio5 MISO
  uio6 SDA       uio7 SCL
  profile 0 uart_tx, 1 uart_rx, 2 spi (one mode at a time), 3 i2c

Dividers come from a nominal 60 MHz system clock and the programs'
cycles_per_bit, as on the board; the bench clock period does not matter.
Runs unchanged on the gate-level netlist (GATES=yes).
"""

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "unit"))
sys.path.insert(0, os.path.join(HERE, "..", "programs"))
import host_driver as H  # noqa: E402
import loader  # noqa: E402
import protocol_models as P  # noqa: E402
from spi_host import SpiHost  # noqa: E402

IMG = loader.load_programs()
F_SYS = 60_000_000
UART_TX, UART_RX, SCK, CSN, MOSI, MISO, SDA, SCL = range(8)
P_UART_TX, P_UART_RX, P_SPI, P_I2C = range(4)
SPI_MODES = {0: ("spi_mode0", 0, 0), 1: ("spi_mode1", 0, 1),
             2: ("spi_mode2", 1, 0), 3: ("spi_mode3", 1, 1)}   # variant, CPOL, CPHA


class Link:
    """16-bit register transfers over the bit-banged host SPI (mode 0)."""

    def __init__(self, dut):
        self.dut = dut
        self.ui = 0b100                                # CS_n idle high
        self.spi = SpiHost(dut.clk, lambda v: self._bit(0, v), lambda v: self._bit(1, v),
                           lambda v: self._bit(2, v), lambda: int(dut.uo_out.value) & 1)

    def _bit(self, n, v):
        self.ui = (self.ui & ~(1 << n)) | (v << n)
        self.dut.ui_in.value = self.ui

    async def wr(self, bank, addr, *words):
        await self.spi.write(bank, addr, list(words))

    async def rd(self, bank, addr, n=1):
        return await self.spi.read(bank, addr, n)


class Board:
    """Devices on the uio pins, stepped every clock at the falling edge, and
    a recorder of every pin's level."""

    def __init__(self, dut, od):
        self.dut, self.od = dut, od
        self.bus = P.Bus()
        self.levels = []
        self.record = False
        self.violations = []
        cocotb.start_soon(self._run())

    def attach(self, *devices):
        self.bus.devices = list(devices)

    async def _run(self):
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            oe, out, lvl = int(d.uio_oe.value), int(d.uio_out.value), int(d.uio_in.value)
            if oe & out & self.od:
                self.violations.append(f"open-drain pin driven high: oe {oe:#04x} out {out:#04x}")
            if self.record:
                self.levels.append(lvl)
            en, val = self.bus.step(lvl)
            d.ext_en.value, d.ext_val.value = en, val

    def line(self, pin):
        return [(v >> pin) & 1 for v in self.levels]


def board_pins(spi_variant="spi_mode0"):
    plan = H.PinPlan()
    H.uart_tx_pins(plan, UART_TX)
    H.uart_rx_pins(plan, UART_RX)
    H.spi_pins(plan, IMG[spi_variant], SCK, MOSI, MISO)
    H.i2c_pins(plan, IMG["i2c"], SDA, SCL)
    return plan


async def bring_up(dut, spi_variant="spi_mode0", verify=False, uart_baud=115_200,
                   i2c_rate=400_000, spi_rate=5_000_000):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0b100
    dut.ext_en.value, dut.ext_val.value = 0, 0
    dut.loop_en.value, dut.loop_src.value, dut.loop_dst.value = 0, 0, 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)
    eng = H.Engine(Link(dut))
    assert await eng.rd(H.BANK_GLOBAL, H.ID) == H.CHIP_ID
    plan = board_pins(spi_variant)
    board = Board(dut, plan.od)
    await eng.load(IMG, verify=verify)
    await eng.set_pins(plan)
    await eng.set_profile(P_UART_TX, H.uart_tx_profile(IMG["uart_tx"], UART_TX, uart_baud, F_SYS))
    await eng.set_profile(P_UART_RX, H.uart_rx_profile(IMG["uart_rx"], UART_RX,
                                                       F_SYS // 32, F_SYS))
    await eng.set_profile(P_SPI, H.spi_profile(IMG[spi_variant], SCK, MOSI, MISO, spi_rate, F_SYS))
    await eng.set_profile(P_I2C, H.i2c_profile(IMG["i2c"], SDA, SCL, i2c_rate, F_SYS))
    return eng, board


@cocotb.test()
async def test_image_loads_and_verifies(dut):
    """The loader's image goes in page by page, reads back word for word, and
    every page holding a program is LOADED."""
    eng, board = await bring_up(dut, verify=True)
    assert await eng.rd(H.BANK_GLOBAL, H.PAGE_STATUS) == IMG.loaded == 0b1111
    st = await eng.status()
    assert st["state"] == H.STOPPED
    assert board.violations == []


@cocotb.test()
async def test_uart_tx_115200(dut):
    """uart_tx at 115200 baud from 60 MHz (CLKDIV 65 + 26/256): the bytes
    decode at the divider's bit period, and the line idles high at IDLE."""
    eng, board = await bring_up(dut)
    div = H.clkdiv(F_SYS, 115_200 * 8)
    assert div == (65, 26)
    bit = 8 * (div[0] + div[1] / 256)
    await eng.start(P_UART_TX)
    st = await eng.status()
    assert st["state"] == H.RUNNING and st["idle"], st
    data = list(b"Hi!\x00\xff")
    board.record = True
    await eng.put(*data)
    await ClockCycles(dut.clk, int(len(data) * 10 * bit + 4 * bit))
    board.record = False
    got, ferr = P.uart_decode(board.line(UART_TX), bit)
    assert (got, ferr) == (data, 0), (got, ferr)
    edges = P.edge_times(board.line(UART_TX))
    width = (edges[-1] - edges[0]) / round((edges[-1] - edges[0]) / bit)
    assert abs(width / bit - 1) < 0.002, f"bit period {width} clk, expected {bit}"
    assert (await eng.status())["idle"]
    assert board.violations == []


@cocotb.test()
async def test_uart_rx_with_errors(dut):
    """uart_rx at f_sys / 32 baud: bytes arrive in RX as byte << 8 (HOST16),
    a framing error and a break each as the flagged word 0xFFFF."""
    eng, board = await bring_up(dut)
    await eng.start(P_UART_RX)
    frames = [("byte", 0x5A), ("ferr", 0x33), ("byte", 0xC3), ("break", 14), ("byte", 0x81),
              ("byte", 0x00), ("byte", 0xFF)]
    src = P.UartSource(UART_RX, 32, frames)
    board.attach(src)
    await ClockCycles(dut.clk, len(src.levels) + 64)
    words = await eng.get(len(frames))
    assert [H.uart_rx_decode(w) for w in words] == [0x5A, None, 0xC3, None, 0x81, 0x00, 0xFF]
    st = await eng.status()
    assert st["idle"] and st["rx_level"] == 0, st


async def spi_transactions(dut, mode):
    variant, cpol, cpha = SPI_MODES[mode]
    pl = IMG[variant]
    eng, board = await bring_up(dut, spi_variant=variant)
    dev = P.SpiDevice(SCK, CSN, MOSI, MISO, cpol, cpha)
    board.attach(dev)
    first = [0x9F, 0x00, 0x5A, 0xFF]
    await eng.start(P_SPI, preload=[H.spi_encode(pl, b) for b in first])
    got = await eng.get(len(first))
    st = await eng.status()
    assert st["idle"], st
    await eng.put(H.spi_encode(pl, 0x3C))
    got += await eng.get(1)
    await ClockCycles(dut.clk, 50)
    replies = [dev.reply(i) for i in range(5)]
    assert dev.errors == [], dev.errors
    assert dev.frames == [list(zip(first, replies[:4])), [(0x3C, replies[4])]], dev.frames
    assert [H.spi_decode(pl, w) for w in got] == replies
    assert board.violations == []


@cocotb.test()
async def test_spi_mode0(dut):
    """SPI mode 0 (spi_cpha0_cs, CPOL 0): a preloaded 4-byte transfer is one
    CSn frame; a later byte is a second frame; MISO comes back in RX."""
    await spi_transactions(dut, 0)


@cocotb.test()
async def test_spi_mode1(dut):
    """SPI mode 1 (spi_cpha1_cs, CPOL 0)."""
    await spi_transactions(dut, 1)


@cocotb.test()
async def test_spi_mode2(dut):
    """SPI mode 2 (spi_cpha0_cs assembled with CPOL=1): SCK idles and parks high."""
    await spi_transactions(dut, 2)


@cocotb.test()
async def test_spi_mode3(dut):
    """SPI mode 3 (spi_cpha1_cs assembled with CPOL=1)."""
    await spi_transactions(dut, 3)


@cocotb.test()
async def test_i2c_transactions(dut):
    """i2c at 400 kHz with a clock-stretching device: write, write + repeated
    START + read, then a NAK from an absent address returns -1, the driver
    recovers with RESTART + STOP, and the bus works again."""
    eng, board = await bring_up(dut)
    dev = P.I2cDevice(SDA, SCL, 0x50, stretch=100)
    board.attach(dev)
    await eng.start(P_I2C)
    i2c = H.I2c(eng, IMG["i2c"], P_I2C)
    assert await i2c.write_blocking(0x50, [0x10, 0xAB, 0xCD, 0xEF]) == 0
    assert dev.mem[0x10:0x13] == [0xAB, 0xCD, 0xEF]
    assert dev.events == ["S", ("addr", 0x50, 0, True), ("w", 0x10, True), ("w", 0xAB, True),
                          ("w", 0xCD, True), ("w", 0xEF, True), "P"], dev.events
    dev.events.clear()
    assert await i2c.write_read(0x50, [0x11], 2) == (0, [0xCD, 0xEF])
    assert dev.events == ["S", ("addr", 0x50, 0, True), ("w", 0x11, True), "Sr",
                          ("addr", 0x50, 1, True), ("r", 0xCD, True), ("r", 0xEF, False),
                          "P"], dev.events
    dev.mem[0x30] = 0x5E
    assert await i2c.write_blocking(0x50, [0x30]) == 0          # set the register pointer
    dev.events.clear()
    assert await i2c.read_blocking(0x50, 1) == (0, [0x5E])
    assert dev.events == ["S", ("addr", 0x50, 1, True), ("r", 0x5E, False), "P"], dev.events
    dev.events.clear()
    assert await i2c.write_blocking(0x51, [0x00]) == -1
    assert dev.events == ["S", ("addr", 0x51, 0, False), "P"], dev.events
    dev.events.clear()
    assert await i2c.write_blocking(0x50, [0x20, 0x42]) == 0
    assert dev.mem[0x20] == 0x42
    assert (await eng.status())["idle"]
    assert board.violations == []


@cocotb.test()
async def test_i2c_100k_timing(dut):
    """i2c at 100 kHz from 60 MHz (CLKDIV 18 + 192/256): SCL rises every 32
    SM cycles, 600 system cycles."""
    eng, board = await bring_up(dut, i2c_rate=100_000)
    dev = P.I2cDevice(SDA, SCL, 0x50)
    board.attach(dev)
    await eng.start(P_I2C)
    assert await H.I2c(eng, IMG["i2c"], P_I2C).write_blocking(0x50, [0x00, 0x99]) == 0
    gaps = [b - a for a, b in zip(dev.scl_rises, dev.scl_rises[1:])]
    data_gaps = [g for g in gaps if 590 <= g <= 610]
    assert len(data_gaps) >= 24, sorted(set(gaps))
    assert abs(sum(data_gaps) / len(data_gaps) - 600) < 1


@cocotb.test()
async def test_switch_protocols(dut):
    """One CTRL write switches protocol; every pin the running program does
    not own keeps its park level (TX high, CSn high, I2C released), also
    while stopped between switches."""
    eng, board = await bring_up(dut)
    spi = P.SpiDevice(SCK, CSN, MOSI, MISO, 0, 0)
    i2c_dev = P.I2cDevice(SDA, SCL, 0x50)
    board.attach(spi, i2c_dev)
    board.record = True
    await eng.start(P_UART_TX)
    await eng.put(0x41)
    await ClockCycles(dut.clk, 6000)
    await eng.start(P_SPI, preload=[H.spi_encode(IMG["spi_mode0"], 0x77)])
    await eng.get(1)
    await eng.start(P_I2C)
    assert await H.I2c(eng, IMG["i2c"], P_I2C).write_blocking(0x50, [0x01, 0x02]) == 0
    await eng.stop()
    await ClockCycles(dut.clk, 20)
    board.record = False
    tx, cs = board.line(UART_TX), board.line(CSN)
    assert P.uart_decode(tx, 8 * (65 + 26 / 256)) == ([0x41], 0)
    first_tx_edge = P.edge_times(tx)[0]
    last_tx_edge = P.edge_times(tx)[-1]
    assert all(tx[last_tx_edge:]), "TX holds its park level after the UART runs"
    assert all(tx[:first_tx_edge])
    assert spi.frames == [[(0x77, spi.reply(0))]] and spi.errors == []
    assert sum(1 for a, b in zip(cs, cs[1:]) if a and not b) == 1, "one CSn frame"
    assert i2c_dev.events[0] == "S" and i2c_dev.events[-1] == "P"
    assert board.levels[-1] >> SDA & 3 == 3, "I2C released after stop"
    assert board.violations == []
