# Unit tests for pio_fifo_pair (src/pio_fifo_pair.sv), FIFO_DEPTH = 4.
# Spec: docs/rtl-modules/pio_fifo_pair.md. Both join bits set: both FIFOs
# have depth 0 (decided Dec 2026).
#
# Inputs are driven at the falling edge; outputs are checked just after the
# rising edge, against a Python reference model stepped the same way.
#
# sm_wdata follows the SM contract: the word of a push accepted on a clock
# edge is presented from just after that edge until the next one (pio_sm
# drives rx_wdata from flops), and the FIFO writes it on that next edge. The
# tests still name the word together with its sm_push; the bench applies it
# to the pin one edge later. The model takes the word at the push.

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

FD = 4
INPUTS = ("join_tx", "join_rx", "restart_pulse", "clear_tx", "clear_rx",
          "host_push", "host_wdata", "host_pop", "sm_pop", "sm_push", "sm_wdata")
PULSES = ("restart_pulse", "clear_tx", "clear_rx", "host_push", "host_pop", "sm_pop", "sm_push")


class Model:
    """Reference model written from the doc's FIFO rules."""

    def __init__(self):
        self.jtx = self.jrx = 0
        self.tx, self.rx = [], []

    def depths(self):
        tx = 0 if self.jrx else (2 * FD if self.jtx else FD)
        rx = 0 if self.jtx else (2 * FD if self.jrx else FD)
        return tx, rx

    def step(self, i):
        tx_d, rx_d = self.depths()
        tx_push = i["host_push"] and len(self.tx) < tx_d
        tx_pop = i["sm_pop"] and len(self.tx) > 0
        rx_push = i["sm_push"] and len(self.rx) < rx_d
        rx_pop = i["host_pop"] and len(self.rx) > 0
        flush = bool(i["restart_pulse"])
        if i["restart_pulse"]:
            self.jtx, self.jrx = i["join_tx"], i["join_rx"]
        if i["clear_tx"] or flush:
            self.tx = []
        else:
            if tx_pop:
                self.tx.pop(0)
            if tx_push:
                self.tx.append(i["host_wdata"])
        if i["clear_rx"] or flush:
            self.rx = []
        else:
            if rx_pop:
                self.rx.pop(0)
            if rx_push:
                self.rx.append(i["sm_wdata"])

    def outputs(self):
        tx_d, rx_d = self.depths()
        o = {"tx_level": len(self.tx), "rx_level": len(self.rx),
             "tx_empty": int(not self.tx), "rx_empty": int(not self.rx),
             "tx_full": int(len(self.tx) >= tx_d), "rx_full": int(len(self.rx) >= rx_d)}
        if self.tx:
            o["tx_head"] = self.tx[0]
        if self.rx:
            o["rx_head"] = self.rx[0]
        return o


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.model = Model()
        self.cycles = 0

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        for n in INPUTS:
            getattr(d, n).value = 0
        d.rst_n.value = 0
        await ClockCycles(d.clk, 2)
        await FallingEdge(d.clk)
        d.rst_n.value = 1

    async def cycle(self, **drive):
        """Drive one cycle (pulses default to 0, join bits persist) and check."""
        d = self.dut
        i = {n: int(getattr(d, n).value) for n in ("join_tx", "join_rx")}
        for n in INPUTS:
            if n in drive:
                i[n] = drive[n]
            elif n in PULSES:
                i[n] = 0
            elif n not in i:
                i[n] = 0
            if n != "sm_wdata":             # applied after the edge, below
                getattr(d, n).value = i[n]
        self.model.step(i)
        self.cycles += 1
        await RisingEdge(d.clk)
        d.sm_wdata.value = i["sm_wdata"]    # word of the push on this edge
        await ReadOnly()
        for name, want in self.model.outputs().items():
            got = int(getattr(d, name).value)
            assert got == want, f"cycle {self.cycles}: {name} = {got:#x}, expected {want:#x} (inputs {drive})"
        await FallingEdge(d.clk)

    async def push_tx(self, *words):
        for w in words:
            await self.cycle(host_push=1, host_wdata=w)

    async def push_rx(self, *words):
        for w in words:
            await self.cycle(sm_push=1, sm_wdata=w)

    async def restart(self, jtx, jrx):
        await self.cycle(restart_pulse=1, join_tx=jtx, join_rx=jrx)


async def new_bench(dut):
    b = Bench(dut)
    await b.start()
    await b.cycle()                 # check reset state: both empty, 4 deep
    return b


@cocotb.test()
async def test_basic_order_and_levels(dut):
    b = await new_bench(dut)
    await b.push_tx(0xA0, 0xA1, 0xA2)
    await b.push_rx(0xB0, 0xB1)
    for _ in range(3):
        await b.cycle(sm_pop=1)
    for _ in range(2):
        await b.cycle(host_pop=1)
    assert int(dut.tx_empty.value) and int(dut.rx_empty.value)


@cocotb.test()
async def test_full_push_and_pop(dut):
    """Full with push and pop together: the pop succeeds, the push does not."""
    b = await new_bench(dut)
    await b.push_tx(1, 2, 3, 4)
    assert int(dut.tx_full.value) == 1 and int(dut.tx_level.value) == 4
    await b.cycle(host_push=1, host_wdata=5, sm_pop=1)
    assert int(dut.tx_level.value) == 3 and int(dut.tx_head.value) == 2
    await b.push_rx(1, 2, 3, 4)
    await b.cycle(sm_push=1, sm_wdata=5, host_pop=1)
    assert int(dut.rx_level.value) == 3


@cocotb.test()
async def test_empty_push_and_pop(dut):
    """Empty with push and pop together: the push succeeds, the pop does not."""
    b = await new_bench(dut)
    await b.cycle(host_push=1, host_wdata=0x55, sm_pop=1)
    assert int(dut.tx_level.value) == 1 and int(dut.tx_head.value) == 0x55
    await b.cycle(sm_push=1, sm_wdata=0x66, host_pop=1)
    assert int(dut.rx_level.value) == 1 and int(dut.rx_head.value) == 0x66


@cocotb.test()
async def test_push_and_pop_mid(dut):
    b = await new_bench(dut)
    await b.push_tx(1, 2)
    await b.cycle(host_push=1, host_wdata=3, sm_pop=1)
    assert int(dut.tx_level.value) == 2 and int(dut.tx_head.value) == 2


@cocotb.test()
async def test_join_tx(dut):
    """FJOIN_TX: TX holds 8 words, RX reads as both full and empty."""
    b = await new_bench(dut)
    await b.restart(1, 0)
    assert int(dut.rx_full.value) == 1 and int(dut.rx_empty.value) == 1
    await b.push_tx(*range(10, 19))             # 9 pushes, the 9th is refused
    assert int(dut.tx_level.value) == 8 and int(dut.tx_full.value) == 1
    await b.cycle(sm_push=1, sm_wdata=1)        # refused
    for _ in range(8):
        await b.cycle(sm_pop=1)


@cocotb.test()
async def test_join_rx(dut):
    """FJOIN_RX: RX holds 8 words, TX reads as both full and empty."""
    b = await new_bench(dut)
    await b.restart(0, 1)
    assert int(dut.tx_full.value) == 1 and int(dut.tx_empty.value) == 1
    await b.push_rx(*range(20, 29))
    assert int(dut.rx_level.value) == 8
    await b.push_tx(7)                          # refused
    for _ in range(8):
        await b.cycle(host_pop=1)


@cocotb.test()
async def test_join_both(dut):
    """Both join bits: both FIFOs disabled (full and empty)."""
    b = await new_bench(dut)
    await b.restart(1, 1)
    for n in ("tx_full", "tx_empty", "rx_full", "rx_empty"):
        assert int(getattr(dut, n).value) == 1, n
    await b.push_tx(1)
    await b.push_rx(2)
    assert int(dut.tx_level.value) == 0 and int(dut.rx_level.value) == 0


@cocotb.test()
async def test_join_latched_on_restart(dut):
    """Changing the join inputs does nothing until RESTART; every RESTART
    flushes both FIFOs, whether or not the join setting changed."""
    b = await new_bench(dut)
    await b.push_tx(1, 2)
    await b.push_rx(3)
    await b.cycle(join_tx=1)                    # no restart: still 4 + 4
    await b.push_tx(4, 5, 6)                    # the 3rd push is refused (depth 4)
    assert int(dut.tx_level.value) == 4
    await b.cycle(join_tx=0)
    await b.restart(0, 0)                       # no change: still flushed
    assert int(dut.tx_level.value) == 0 and int(dut.rx_level.value) == 0
    await b.push_tx(7)
    await b.push_rx(8)
    await b.restart(1, 0)                       # change: flushed, TX joined to 8
    assert int(dut.tx_level.value) == 0 and int(dut.rx_level.value) == 0
    await b.push_tx(*range(9))                  # the 9th push is refused (depth 8)
    assert int(dut.tx_level.value) == 8
    await b.restart(0, 0)


@cocotb.test()
async def test_clear_wins(dut):
    b = await new_bench(dut)
    await b.push_tx(1, 2)
    await b.push_rx(3, 4)
    await b.cycle(clear_tx=1, host_push=1, host_wdata=9, sm_pop=1)
    assert int(dut.tx_level.value) == 0 and int(dut.rx_level.value) == 2
    await b.cycle(clear_rx=1, sm_push=1, sm_wdata=9)
    assert int(dut.rx_level.value) == 0


@cocotb.test()
async def test_random_against_model(dut):
    """Random traffic, clears and join changes, checked every cycle."""
    b = await new_bench(dut)
    rng = random.Random(5)
    for _ in range(4000):
        drive = {
            "host_push": int(rng.random() < 0.5), "host_wdata": rng.getrandbits(32),
            "sm_pop": int(rng.random() < 0.45),
            "sm_push": int(rng.random() < 0.5), "sm_wdata": rng.getrandbits(32),
            "host_pop": int(rng.random() < 0.45),
            "clear_tx": int(rng.random() < 0.01), "clear_rx": int(rng.random() < 0.01),
        }
        if rng.random() < 0.02:
            drive["join_tx"] = int(rng.random() < 0.4)
            drive["join_rx"] = int(rng.random() < 0.4)
        if rng.random() < 0.02:
            drive["restart_pulse"] = 1
        await b.cycle(**drive)
