"""Unit tests for gpio_fabric (src/gpio_fabric.sv).

A Python model of the five stages (docs/rtl-modules/gpio_fabric.md) runs
alongside random inputs. Every cycle also checks the safety rules the formal
step will prove, against the values registered with the pad (pin_en and
od_mask one cycle earlier):
  - no pin outside PIN_EN is driven;
  - no open-drain pin is driven high;
  - while the SM is not running, enabled pins show their park levels.
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer


def stages(i):
    """Next pad (oe, out) from one cycle's inputs, per pin, as the doc's table."""
    pin_en, od = i["pin_en"], i["od_mask"]
    oe = val = 0
    for p in range(8):
        b = 1 << p
        e, o = bool(pin_en & b), bool(od & b)
        oe1 = bool(i["dir_d"] & b) and e                       # 1 pin enable
        v1 = bool(i["out_d"] & b)
        oe2, v2 = (oe1 and not v1, False) if o else (oe1, v1)  # 2 open-drain
        oe3, v3 = oe2, v2                                      # 3 injector
        if i["fi_active_d"] and p == i["fi_target"]:
            m = i["fi_mode"]
            if m == 0:
                oe3, v3 = e, False
            elif m == 1:
                oe3, v3 = (False, False) if o else (e, True)
            elif m == 2:
                oe3, v3 = False, False
            else:
                if o:
                    oe3, v3 = oe1 and v1, False                # low <-> released
                else:
                    oe3, v3 = oe2, (not v2) if oe2 else v2      # released stays
        if not i["sm_running"]:                                # 4 park / state
            pv = bool(i["park_val"] & b)
            pe = bool(i["park_en"] & b) and e
            oe3, v3 = (pe and not pv, False) if o else (pe, pv)
        oe |= int(oe3) << p
        val |= int(v3) << p
    return oe, val


def rand_inputs(rng):
    return {"out_d": rng.getrandbits(8), "dir_d": rng.getrandbits(8),
            "sm_running": int(rng.random() < 0.8), "pin_en": rng.getrandbits(8),
            "od_mask": rng.getrandbits(8), "park_en": rng.getrandbits(8),
            "park_val": rng.getrandbits(8), "fi_active_d": int(rng.random() < 0.3),
            "fi_target": rng.randrange(8), "fi_mode": rng.randrange(4)}


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    for n in ("out_d", "dir_d", "sm_running", "pin_en", "od_mask", "sync_bypass", "park_en",
              "park_val", "fi_active_d", "fi_target", "fi_mode", "uio_in"):
        getattr(dut, n).value = 0
    dut.ena.value = 1
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0, "pads released in reset"
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1


@cocotb.test()
async def test_random_against_model(dut):
    """Random inputs every cycle; pads match the model one edge later; safety rules hold."""
    await setup(dut)
    rng = random.Random(5)
    for cyc in range(4000):
        i = rand_inputs(rng)
        for k, v in i.items():
            getattr(dut, k).value = v
        want = stages(i)
        await RisingEdge(dut.clk)
        await ReadOnly()
        oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
        assert (oe, out & oe) == (want[0], want[1] & want[0]), \
            f"cycle {cyc}: oe/out {oe:08b}/{out:08b}, model {want[0]:08b}/{want[1]:08b}, {i}"
        assert oe & ~i["pin_en"] & 0xFF == 0, f"cycle {cyc}: pin outside PIN_EN driven"
        assert oe & out & i["od_mask"] == 0, f"cycle {cyc}: open-drain pin driven high"
        if not i["sm_running"]:
            pe = i["pin_en"] & i["park_en"]
            assert oe & ~pe & 0xFF == 0, f"cycle {cyc}: not running, non-park pin driven"
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_ena_gates_outputs(dut):
    """ena low forces every uio_oe to 0."""
    await setup(dut)
    dut.dir_d.value, dut.pin_en.value, dut.sm_running.value, dut.out_d.value = 0xFF, 0xFF, 1, 0x5A
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0xFF and int(dut.uio_out.value) == 0x5A
    await FallingEdge(dut.clk)
    dut.ena.value = 0
    await Timer(1, unit="ns")
    assert int(dut.uio_oe.value) == 0
    dut.ena.value = 1


@cocotb.test()
async def test_input_sync_and_bypass(dut):
    """pins_in follows uio_in two edges later through q2, one edge later through the bypass."""
    await setup(dut)
    rng = random.Random(8)
    hist = [0, 0, 0]
    byp = 0x0F
    dut.sync_bypass.value = byp
    for cyc in range(300):
        v = rng.getrandbits(8)
        dut.uio_in.value = v
        await RisingEdge(dut.clk)
        hist = [v] + hist[:2]
        await ReadOnly()
        want = (hist[0] & byp) | (hist[1] & ~byp & 0xFF)
        if cyc >= 2:
            assert int(dut.pins_in.value) == want, f"cycle {cyc}"
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_injector_modes_directed(dut):
    """Each injector mode on a push-pull and an open-drain pin, from driven-high, low, released."""
    await setup(dut)
    cases = []
    for od in (0, 1):
        for state in ("high", "low", "released"):
            for mode in range(4):
                cases.append((od, state, mode))
    for od, state, mode in cases:
        i = {"out_d": 0x08 if state == "high" else 0, "dir_d": 0 if state == "released" else 0x08,
             "sm_running": 1, "pin_en": 0x08, "od_mask": 0x08 if od else 0, "park_en": 0,
             "park_val": 0, "fi_active_d": 1, "fi_target": 3, "fi_mode": mode}
        for k, v in i.items():
            getattr(dut, k).value = v
        await RisingEdge(dut.clk)
        await ReadOnly()
        oe, out = (int(dut.uio_oe.value) >> 3) & 1, (int(dut.uio_out.value) >> 3) & 1
        level = "Z" if not oe else str(out)
        if mode == 0:
            want = "0"
        elif mode == 1:
            want = "Z" if od else "1"
        elif mode == 2:
            want = "Z"
        elif od:
            want = {"high": "0", "low": "Z", "released": "Z"}[state]
        else:
            want = {"high": "0", "low": "1", "released": "Z"}[state]
        assert level == want, f"od={od} {state} mode {mode}: pin {level}, expected {want}"
        await FallingEdge(dut.clk)
