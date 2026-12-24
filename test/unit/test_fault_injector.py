"""Unit tests for fault_injector (src/fault_injector.sv).

Timing contract (docs/rtl-modules/fault_injector.md): with T the cycle in
which the COUNT-th event is seen, active_d is high for cycles T + DELAY to
T + DELAY + WIDTH - 1. A pin edge is seen in the cycle pins_in changes; a
FITRIG pulse is registered first, so it is seen one cycle after the pulse.
State: 0 idle, 1 armed, 2 waiting or active, 3 done; busy = armed, waiting
or active. Cancel wins over arm; leaving RUNNING aborts to idle.
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer


def pack_cfg(trig_src=0, target=0, trigger=0, edge_rising=1, mode=0, count=1, delay=0, width=1):
    return ((trig_src << 57) | (target << 54) | (trigger << 51) | (edge_rising << 50) |
            (mode << 48) | (count << 32) | (delay << 16) | width)


class Bench:
    def __init__(self, dut):
        self.dut = dut

    async def start(self, clock=True):
        d = self.dut
        if clock:
            cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.cfg.value = pack_cfg()
        for n in ("ext_trig_pulse", "arm_pulse", "cancel_pulse", "pins_in", "sm_running"):
            getattr(d, n).value = 0
        d.rst_n.value = 0
        await RisingEdge(d.clk)
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1

    async def cycle(self, **kw):
        """Drive one cycle's inputs (clock low), return (active_d, state, busy)
        sampled in this cycle, then step to the next falling edge."""
        d = self.dut
        d.ext_trig_pulse.value = kw.get("trig", 0)
        d.arm_pulse.value = kw.get("arm", 0)
        d.cancel_pulse.value = kw.get("cancel", 0)
        if "pins" in kw:
            d.pins_in.value = kw["pins"]
        if "running" in kw:
            d.sm_running.value = kw["running"]
        await Timer(1, unit="ns")
        r = (int(d.active_d.value), int(d.state.value), int(d.busy.value))
        await RisingEdge(d.clk)
        await ReadOnly()
        r = r + (int(d.active_q.value),)
        await FallingEdge(d.clk)
        return r


@cocotb.test()
async def test_edge_count_delay_width(dut):
    """COUNT rising edges on the trigger pin, DELAY, then WIDTH cycles of active_d."""
    for n, (count, delay, width) in enumerate(((1, 0, 1), (3, 0, 4), (2, 5, 3), (4, 17, 9))):
        b = Bench(dut)
        await b.start(clock=(n == 0))
        dut.cfg.value = pack_cfg(trigger=5, count=count, delay=delay, width=width)
        await b.cycle(running=1, pins=0)
        r = await b.cycle(arm=1)
        assert r[1] == 0
        trace, t_seen = [], None
        level, edges = 0, 0
        for cyc in range(count * 6 + delay + width + 10):
            if cyc % 3 == 0 and edges < count:
                level ^= 1
                if level:
                    edges += 1
                    if edges == count:
                        t_seen = cyc
            r = await b.cycle(pins=level << 5)
            trace.append(r)
        act = [c for c, r in enumerate(trace) if r[0]]
        assert act == list(range(t_seen + delay, t_seen + delay + width)), \
            f"count {count} delay {delay} width {width}: active {act}, edge seen at {t_seen}"
        # active_q is active_d one edge later (aligned with the pads)
        assert [c for c, r in enumerate(trace) if r[3]] == act
        assert trace[-1][1] == 3 and trace[-1][2] == 0, "done, not busy"
        assert all(r[1] == 1 and r[2] for r in trace[:t_seen]), "armed and busy while counting"


@cocotb.test()
async def test_falling_edges_only(dut):
    """edge_rising = 0 counts falling edges; rising edges do nothing."""
    b = Bench(dut)
    await b.start()
    dut.cfg.value = pack_cfg(trigger=2, edge_rising=0, count=2, width=2)
    await b.cycle(running=1, pins=0)
    await b.cycle(arm=1)
    seq = [4, 4, 0, 0, 4, 4, 0, 0, 0, 0]   # rise, fall, rise, fall
    act = []
    for c, p in enumerate(seq):
        r = await b.cycle(pins=p)
        if r[0]:
            act.append(c)
    assert act == [6, 7], act


@cocotb.test()
async def test_fitrig_registered(dut):
    """trig_src = 1: a FITRIG pulse is seen one cycle later; pin edges are ignored."""
    b = Bench(dut)
    await b.start()
    dut.cfg.value = pack_cfg(trig_src=1, trigger=0, count=2, delay=3, width=2)
    await b.cycle(running=1)
    await b.cycle(arm=1)
    trace = []
    for c in range(20):
        trace.append(await b.cycle(trig=int(c in (2, 6)), pins=(c & 1)))
    act = [c for c, r in enumerate(trace) if r[0]]
    assert act == [7 + 3, 7 + 4], act   # pulse at 6, seen at 7, +DELAY


@cocotb.test()
async def test_cancel_abort_rearm(dut):
    """Cancel wins over arm; leaving RUNNING aborts; arming while stopped waits for RUNNING."""
    b = Bench(dut)
    await b.start()
    dut.cfg.value = pack_cfg(trig_src=1, count=1, delay=0, width=50)
    await b.cycle(running=1)
    r = await b.cycle(arm=1, cancel=1)
    r = await b.cycle()
    assert r[1] == 0, "cancel wins over arm"
    await b.cycle(arm=1)
    await b.cycle(trig=1)
    r = await b.cycle()
    assert r[0] == 1 and r[1] == 1, "fires in the cycle the event is seen"
    r = await b.cycle()
    assert r[0] == 1 and r[1] == 2
    r = await b.cycle(running=0)
    assert r[0] == 0, "not running: no disturbance"
    r = await b.cycle()
    assert r[1] == 0 and r[2] == 0, "leaving RUNNING aborts to idle"
    # Arm while stopped: stays armed; FITRIG-like events only count while running.
    await b.cycle(arm=1)
    for _ in range(5):
        r = await b.cycle(trig=1)
    assert r[1] == 1 and r[0] == 0
    await b.cycle(running=1)
    await b.cycle(trig=1)
    r = await b.cycle()
    assert r[0] == 1
    r = await b.cycle(cancel=1)
    assert r[0] == 0
    r = await b.cycle()
    assert r[1] == 0


class Model:
    def __init__(self):
        self.st, self.cnt, self.tmr, self.trig_q, self.pin_q, self.run_q = "IDLE", 0, 0, 0, 0, 0

    def cycle(self, cfg, trig, arm, cancel, pins, running):
        pin = (pins >> cfg["trigger"]) & 1
        edge = (pin and not self.pin_q) if cfg["edge_rising"] else (not pin and self.pin_q)
        evt = running and (self.trig_q if cfg["trig_src"] else edge)
        leave = self.run_q and not running
        fire = self.st == "ARMED" and evt and self.cnt + 1 == cfg["count"]
        wait_end = self.st == "WAIT" and self.tmr == 1
        start = (fire and cfg["delay"] == 0) or wait_end
        active = (not cancel and not arm and running) and (start or self.st == "ACTIVE")
        busy = self.st in ("ARMED", "WAIT", "ACTIVE")
        state = {"IDLE": 0, "ARMED": 1, "DONE": 3}.get(self.st, 2)
        out = (int(active), state, int(busy))
        self.trig_q, self.pin_q, self.run_q = trig, pin, running
        if cancel:
            self.st = "IDLE"
        elif arm:
            self.st, self.cnt = "ARMED", 0
        elif leave and busy:
            self.st = "IDLE"
        elif self.st == "ARMED" and evt:
            if fire:
                if cfg["delay"]:
                    self.st, self.tmr = "WAIT", cfg["delay"]
                elif cfg["width"] == 1:
                    self.st = "DONE"
                else:
                    self.st, self.tmr = "ACTIVE", cfg["width"] - 1
            else:
                self.cnt += 1
        elif self.st == "WAIT":
            if wait_end:
                if cfg["width"] == 1:
                    self.st = "DONE"
                else:
                    self.st, self.tmr = "ACTIVE", cfg["width"] - 1
            else:
                self.tmr -= 1
        elif self.st == "ACTIVE":
            if self.tmr == 1:
                self.st = "DONE"
            else:
                self.tmr -= 1
        return out


@cocotb.test()
async def test_random_against_model(dut):
    """Random events, arms, cancels and RUNNING changes; checked every cycle."""
    b = Bench(dut)
    await b.start()
    rng = random.Random(21)
    m = Model()
    cfg = None
    running = 1
    for cyc in range(6000):
        if cfg is None or (rng.random() < 0.01 and m.st in ("IDLE", "DONE")):
            cfg = {"trig_src": rng.randrange(2), "trigger": rng.randrange(8),
                   "edge_rising": rng.randrange(2), "count": rng.randint(1, 4),
                   "delay": rng.choice([0, 0, 1, rng.randint(2, 20)]),
                   "width": rng.choice([1, rng.randint(2, 15)])}
            dut.cfg.value = pack_cfg(**cfg)
        if rng.random() < 0.01:
            running ^= 1
        kw = dict(trig=int(rng.random() < 0.15), arm=int(rng.random() < 0.03),
                  cancel=int(rng.random() < 0.01), pins=rng.getrandbits(8), running=running)
        want = m.cycle(cfg, kw["trig"], kw["arm"], kw["cancel"], kw["pins"], running)
        got = await b.cycle(**kw)
        assert got[:3] == want, f"cycle {cyc}: {got[:3]} model {want} ({m.st}, cfg {cfg}, {kw})"
