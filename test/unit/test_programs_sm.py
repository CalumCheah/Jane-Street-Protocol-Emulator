"""The ported pico-examples programs on pio_sm, in lockstep with the model.

Runs in the pio_sm bench (unit/pio_sm_tb.sv, `make BENCH=pio_sm`) next to
test_pio_sm.py, and reuses its SmBench: every cycle the RTL and the
reference model (sm_ref.py) must agree on fetch address, FIFO strobes, pin
writes, PC, state, registers, FIFOs and pin latches. On top of that a device
model from protocol_models.py judges the pins as a real UART, SPI or I2C
device would, and the host side checks what comes back in RX.

The image is the real one: programs/loader.py assembles programs/*.pio with
programs/pioasm_x.py and packs them by their .page sidecars, and the profile
fields come from programs/host_driver.py. The pins read the bus level
directly (no pad register or synchronizer here; test_programs.py covers
those through the chip's pads). Dividers are 1 so the runs stay short.
"""

import os
import sys

import cocotb

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "programs"))
import host_driver as H  # noqa: E402
import loader  # noqa: E402
import protocol_models as P  # noqa: E402
from test_pio_sm import SmBench, start_clock  # noqa: E402

IMG = loader.load_programs()
UART_TX, UART_RX, SCK, CSN, MOSI, MISO, SDA, SCL = range(8)
SPI_MODES = {0: ("spi_mode0", 0, 0), 1: ("spi_mode1", 0, 1),
             2: ("spi_mode2", 1, 0), 3: ("spi_mode3", 1, 1)}   # variant, CPOL, CPHA


class Rig:
    """SmBench plus a board: bus levels from the model's pin latches and the
    devices, a host that pushes queued TX words when there is room and pops
    RX words as soon as they arrive."""

    def __init__(self, dut, fields, plan, devices):
        self.b = SmBench(dut, cfg=fields, pin_en=plan.pin_en, park_en=plan.park_en,
                         park_val=plan.park_val)
        self.od = plan.od
        self.bus = P.Bus(devices)
        self.tx = []

    async def start(self):
        await self.b.start(IMG.mem)
        await self.b.go()

    async def restart(self):
        await self.b.step(restart=1, pins=self.level())

    @property
    def rx(self):
        return self.b.rx_log

    def level(self):
        m = self.b.model
        oe, out = P.chip_drive(m.out, m.dir, self.b.pin_en, self.od)
        return self.bus.level(oe, out)

    async def run(self, n, until=None, settle=4):
        """Up to n cycles, or until `until()` holds; then `settle` more, so
        the devices see the levels of the last commit edge."""
        for _ in range(n):
            m = self.b.model
            lvl = self.level()
            txf = self.tx.pop(0) if self.tx and not m.tx.full() else None
            await self.b.step(pins=lvl, txf=txf, rxf_pop=int(not m.rx.empty()))
            self.bus.step(lvl)
            if until is not None and until():
                if settle:
                    await self.run(settle, settle=0)
                return
        assert until is None, (f"condition not reached: pc {self.b.model.pc} tx {self.tx} "
                               f"fifo tx {self.b.model.tx.q} rx {self.rx}")

    def idle(self):
        m = self.b.model
        return not self.tx and m.idle and not m.tx.q and not m.rx.q


@cocotb.test()
async def test_uart_tx_program(dut):
    """uart_tx: bytes come out 8N1 at 8 SM cycles per bit; IDLE at the pull."""
    start_clock(dut)
    pl = IMG["uart_tx"]
    plan = H.uart_tx_pins(H.PinPlan(), UART_TX)
    rec = P.LineRecorder(UART_TX)
    rig = Rig(dut, H.uart_tx_profile(pl, UART_TX, div=(1, 0)), plan, [rec])
    await rig.start()
    data = [0x55, 0xC3, 0x00, 0xFF]
    rig.tx = list(data)
    await rig.run(len(data) * 80 + 40)
    assert P.uart_decode(rec.levels, 8) == (data, 0)
    edges = P.edge_times(rec.levels)
    assert all((b - a) % 8 == 0 for a, b in zip(edges, edges[1:])), "bit edges on 8-cycle grid"
    assert rig.b.model.idle and rig.b.model.pc == pl.idle_pc


@cocotb.test()
async def test_uart_rx_program(dut):
    """uart_rx: good frames push byte << 24; a framing error and a break each
    push the flagged word 0xFFFFFFFF (was IRQ 4) and the receiver resyncs."""
    start_clock(dut)
    pl = IMG["uart_rx"]
    plan = H.uart_rx_pins(H.PinPlan(), UART_RX)
    frames = [("byte", 0x5A), ("ferr", 0x33), ("byte", 0xC3), ("break", 12), ("byte", 0x81),
              ("byte", 0x00)]
    src = P.UartSource(UART_RX, 8, frames)
    rig = Rig(dut, H.uart_rx_profile(pl, UART_RX, div=(1, 0)), plan, [src])
    await rig.start()
    await rig.run(len(src.levels) + 40)
    assert rig.rx == [0x5A << 24, 0xFFFFFFFF, 0xC3 << 24, 0xFFFFFFFF, 0x81 << 24, 0], \
        [hex(w) for w in rig.rx]
    assert rig.b.model.idle and rig.b.model.pc == pl.idle_pc


async def spi_mode(dut, mode):
    variant, cpol, cpha = SPI_MODES[mode]
    pl = IMG[variant]
    assert pl.define("CPOL") == cpol
    plan = H.spi_pins(H.PinPlan(), pl, SCK, MOSI, MISO)
    dev = P.SpiDevice(SCK, CSN, MOSI, MISO, cpol, cpha)
    rig = Rig(dut, H.spi_profile(pl, SCK, MOSI, MISO, div=(1, 0)), plan, [dev])
    await rig.start()
    first, second = [0x3C, 0x81, 0xFF], [0x5A]
    rig.tx = [b << 24 for b in first]                 # OUT shifts left: MSB at [31]
    await rig.run(400, until=rig.idle)
    rig.tx = [b << 24 for b in second]
    await rig.run(400, until=rig.idle)
    replies = [dev.reply(i) for i in range(4)]
    assert dev.errors == [], dev.errors
    assert dev.frames == [list(zip(first, replies[:3])), list(zip(second, replies[3:]))], \
        f"mode {mode}: CSn frames {dev.frames} cur {dev.cur} pc {rig.b.model.pc} rx {rig.rx} tx {rig.b.model.tx.q} cyc {rig.b.cycles}"
    assert rig.rx == replies, f"mode {mode}: RX {rig.rx}"
    assert rig.b.model.pc == pl.idle_pc


@cocotb.test()
async def test_spi_programs(dut):
    """spi_cpha0_cs / spi_cpha1_cs in all four modes: CSn stays low across
    back-to-back words (the `mov y, status` edit) and rises when TX empties;
    the device samples and shifts on the edges of its mode."""
    start_clock(dut)
    for mode in range(4):
        await spi_mode(dut, mode)


@cocotb.test()
async def test_i2c_program(dut):
    """i2c: START/STOP/RSTART routines dispatched by address (was out exec),
    write and repeated-START read with clock stretching, then an unexpected
    NAK pushes 0xFFFFFFFF and halts (was irq wait), and RESTART recovers."""
    start_clock(dut)
    pl = IMG["i2c"]
    plan = H.i2c_pins(H.PinPlan(), pl, SDA, SCL)
    dev = P.I2cDevice(SDA, SCL, 0x50, stretch=40)
    rig = Rig(dut, H.i2c_profile(pl, SDA, SCL, div=(1, 0)), plan, [dev])
    await rig.start()

    def put(*w16):
        rig.tx += [w << 16 for w in w16]              # HOST16 places words in [31:16]

    start, stop, rstart = (H.i2c_routine_word(pl, r) for r in ("start", "stop", "rstart"))
    d = H.i2c_data_word
    put(start, d(0x50 << 1), d(0x10), d(0xAB), d(0xCD, final=True), stop)
    await rig.run(3000, until=rig.idle)
    assert dev.events == ["S", ("addr", 0x50, 0, True), ("w", 0x10, True), ("w", 0xAB, True),
                          ("w", 0xCD, True), "P"], dev.events
    assert dev.mem[0x10:0x12] == [0xAB, 0xCD]
    assert rig.rx == [0xA0, 0x10, 0xAB, 0xCD], "echoes of the written bytes"

    del rig.rx[:]
    dev.events.clear()
    put(start, d(0x50 << 1), d(0x10), rstart, d((0x50 << 1) | 1), d(0xFF, nak=False),
        d(0xFF, final=True, nak=True), stop)
    await rig.run(10000, until=rig.idle)
    assert dev.events == ["S", ("addr", 0x50, 0, True), ("w", 0x10, True), "Sr",
                          ("addr", 0x50, 1, True), ("r", 0xAB, True), ("r", 0xCD, False),
                          "P"], dev.events
    assert rig.rx == [0xA0, 0x10, 0xA1, 0xAB, 0xCD]
    gaps = [b - a for a, b in zip(dev.scl_rises, dev.scl_rises[1:])]
    # The device held SCL low 40 cycles after edges inside bytes; the bits it
    # stretched last longer than 32 cycles, and the data above still arrived.
    assert max(gaps) >= 40 + 16, f"no stretched SCL period: {sorted(set(gaps))}"

    del rig.rx[:]
    dev.events.clear()
    put(start, d(0x51 << 1), d(0x00), stop)           # nobody at 0x51
    await rig.run(1500, until=lambda: rig.b.model.pc == pl.addr("halt") and rig.rx)
    await rig.run(20)
    assert rig.rx == [0xA2, 0xFFFFFFFF], [hex(w) for w in rig.rx]
    assert rig.b.model.pc == pl.addr("halt"), "halted, waiting for the host"
    assert dev.events == ["S", ("addr", 0x51, 0, False)]
    rig.tx = []
    await rig.restart()                               # pio_i2c_resume_after_error
    put(stop)
    await rig.run(400, until=rig.idle)
    assert dev.events[-1] == "P"
    assert rig.b.model.pc == pl.idle_pc
