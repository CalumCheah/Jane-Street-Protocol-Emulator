"""Unit tests for the OUT and DIR latches in pio_pin_latch."""

import cocotb
from cocotb.triggers import Timer


async def cycle(dut, before, after, **inputs):
    """Drive inputs with the clock low and check next state and capture."""
    for name, value in inputs.items():
        getattr(dut, name).value = value
    await Timer(5, unit="ns")

    if before is not None:
        registered = (int(dut.out_q.value), int(dut.dir_q.value))
        assert registered == before, f"before rising edge: OUT/DIR {registered}, expected {before}"
    next_state = (int(dut.out_d.value), int(dut.dir_d.value))
    assert next_state == after, f"combinational OUT/DIR {next_state}, expected {after}"

    dut.clk.value = 1
    await Timer(5, unit="ns")
    registered = (int(dut.out_q.value), int(dut.dir_q.value))
    assert registered == after, f"after rising edge: OUT/DIR {registered}, expected {after}"
    dut.clk.value = 0


async def reset(dut):
    dut.clk.value = 0
    await cycle(
        dut, None, (0, 0), rst_n=0, restart_park=0,
        pin_en=0xFF, park_en=0, park_val=0,
        pw_we=0, pw_val=0, pw_dir=0, ss_we=0, ss_val=0, ss_dir=0,
    )


@cocotb.test()
async def test_synchronous_reset(dut):
    await reset(dut)
    await cycle(
        dut, (0, 0), (0xFF, 0xFF), rst_n=1,
        pw_we=0xFF, pw_val=0xFF, ss_we=0xFF, ss_val=0xFF, ss_dir=1,
    )
    await cycle(
        dut, (0xFF, 0xFF), (0, 0), rst_n=0,
        restart_park=1, park_en=0xFF, park_val=0xFF,
    )
    await cycle(dut, (0, 0), (0, 0))
    await cycle(dut, (0, 0), (0, 0), rst_n=1, restart_park=0, pw_we=0, ss_we=0)


@cocotb.test()
async def test_write_enables_and_park_outside_pin_en(dut):
    await reset(dut)
    await cycle(dut, (0, 0), (0xA5, 0), rst_n=1, pw_we=0xFF, pw_val=0xA5)
    await cycle(dut, (0xA5, 0), (0xA5, 0x5A), pw_dir=1, pw_val=0x5A)

    # Only pins 0 and 7 accept writes. Pins 1 to 6 take their park levels.
    await cycle(
        dut, (0xA5, 0x5A), (0x3C, 0xE7), pin_en=0x81, park_val=0x3C, park_en=0x66,
        pw_we=0xC3, pw_val=0x02, pw_dir=0, ss_we=0xFF, ss_val=0xFF, ss_dir=1,
    )
    await cycle(dut, (0x3C, 0xE7), (0x3C, 0x66), pin_en=0, pw_val=0xFF, ss_val=0)
    # Pins added to PIN_EN start at their park levels and then hold.
    await cycle(
        dut, (0x3C, 0x66), (0x3C, 0x66), pin_en=0xFF,
        pw_we=0, pw_val=0, pw_dir=1, ss_we=0, ss_val=0xFF, ss_dir=0,
    )
    # A side-set-only update still commits.
    await cycle(dut, (0x3C, 0x66), (0xBC, 0x66), ss_we=0x80)


@cocotb.test()
async def test_side_set_priority(dut):
    await reset(dut)
    await cycle(
        dut, (0, 0), (0x33, 0), rst_n=1,
        pw_we=0x3C, pw_val=0x3C, ss_we=0x0F, ss_val=0x03,
    )
    await cycle(
        dut, (0x33, 0), (0x33, 0x6C),
        pw_dir=1, pw_we=0xF0, pw_val=0xA0, ss_dir=1, ss_we=0xCC, ss_val=0x4C,
    )

    # Both writes apply when they address the same pins on different latches.
    await cycle(
        dut, (0x33, 0x6C), (0xB2, 0x6D),
        pw_dir=0, pw_we=0x81, pw_val=0x80, ss_we=0x81, ss_val=0x01,
    )
    await cycle(dut, (0xB2, 0x6D), (0x33, 0xEC), pw_dir=1, ss_dir=0)


@cocotb.test()
async def test_restart_loads_park_vectors(dut):
    await reset(dut)
    await cycle(
        dut, (0, 0), (0xFF, 0xFF), rst_n=1,
        pw_we=0xFF, pw_val=0xFF, ss_we=0xFF, ss_val=0xFF, ss_dir=1,
    )
    await cycle(
        dut, (0xFF, 0xFF), (0xA6, 0x59), restart_park=1,
        pin_en=0x81, park_val=0xA6, park_en=0x59, pw_val=0x81, ss_val=0,
    )
    # Pins 0 and 7 (in PIN_EN) keep their values; pins 1 to 6 follow park.
    await cycle(
        dut, (0xA6, 0x59), (0xFE, 0x01), restart_park=0,
        park_val=0xFF, park_en=0, pw_we=0, ss_we=0,
    )
    await cycle(dut, (0xFE, 0x01), (0x7F, 0x01), pw_we=0xFF, pw_val=0x01)
