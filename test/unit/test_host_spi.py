"""Unit tests for host_spi (src/host_spi.sv).

A bit-banged SPI host (spi_host.py, mode 0, SCK = clk / 12) drives the pins;
a Python responder stands in for register_map: it accepts requests, answers
after a set number of cycles (up to the 4-cycle contract), and records
requests, rd_commit and partial_error pulses.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

from spi_host import SpiHost


class Responder:
    def __init__(self, dut, delay=1):
        self.dut = dut
        self.delay = delay          # cycles from accept to rsp_valid (1 to 4)
        self.regs = {}              # (bank, addr) -> list of read words, in order
        self.refuse = set()         # (bank, addr) refused
        self.requests = []          # (write, bank, addr, rsvd, wdata)
        self.commits = 0
        self.partials = 0
        self.max_outstanding = 0

    async def run(self):
        d = self.dut
        d.req_ready.value = 1
        d.rsp_valid.value = 0
        d.rsp_rdata.value = 0
        d.rsp_error.value = 0
        pending = None              # (cycles left, rdata, error)
        while True:
            await RisingEdge(d.clk)
            await ReadOnly()
            if int(d.rd_commit.value):
                self.commits += 1
            if int(d.partial_error.value):
                self.partials += 1
            accept = int(d.req_valid.value) and int(d.req_ready.value)
            req = None
            if accept:
                assert pending is None, "host_spi: second request while one is outstanding"
                req = (int(d.req_write.value), int(d.req_bank.value), int(d.req_addr.value),
                       int(d.req_rsvd.value), int(d.req_wdata.value))
                self.requests.append(req)
            await FallingEdge(d.clk)
            d.rsp_valid.value = 0
            if pending is not None:
                left, data, err = pending
                if left == 1:
                    d.rsp_valid.value, d.rsp_rdata.value, d.rsp_error.value = 1, data, err
                    pending = None
                else:
                    pending = (left - 1, data, err)
            if req is not None:
                write, bank, addr, _, _ = req
                key = (bank, addr)
                err = int(key in self.refuse)
                data = 0
                if not write and not err:
                    seq = self.regs.get(key, [0])
                    data = seq.pop(0) if len(seq) > 1 else seq[0]
                pending = (self.delay, data, err)
            d.req_ready.value = int(pending is None)


async def setup(dut, delay=1):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    spi = SpiHost(dut.clk, dut.spi_sck, dut.spi_mosi, dut.spi_cs_n, dut.spi_miso)
    await spi.idle()
    dut.rst_n.value = 0
    rsp = Responder(dut, delay)
    cocotb.start_soon(rsp.run())
    await ClockCycles(dut.clk, 4)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 8)
    return spi, rsp


@cocotb.test()
async def test_idle_after_reset(dut):
    """Leaving reset with CS_n high starts no frame; MISO is low while CS_n is high."""
    spi, rsp = await setup(dut)
    for _ in range(40):
        await RisingEdge(dut.clk)
        assert int(dut.spi_miso.value) == 0
    assert rsp.requests == [] and rsp.partials == 0 and rsp.commits == 0


@cocotb.test()
async def test_write_frame(dut):
    """Each 16-bit word after the header is one write request with the header's fields."""
    spi, rsp = await setup(dut)
    await spi.write(7, 0x09, [0x1234, 0xBEEF, 0x0001])
    assert rsp.requests == [(1, 7, 0x09, 0, 0x1234), (1, 7, 0x09, 0, 0xBEEF),
                            (1, 7, 0x09, 0, 0x0001)]
    assert rsp.commits == 0 and rsp.partials == 0
    await spi.write(2, 0xA5, 0x5A5A, rsvd=0x3)
    assert rsp.requests[-1] == (1, 2, 0xA5, 1, 0x5A5A), "header [11:8] non-zero -> req_rsvd"


@cocotb.test()
async def test_read_burst(dut):
    """Read: first request after the header, one look-ahead per word; MISO returns the data."""
    spi, rsp = await setup(dut)
    for delay in (1, 2, 4):
        rsp.delay = delay
        rsp.requests, rsp.commits = [], 0
        rsp.regs[(4, 0x0B)] = [0x1111, 0x2222, 0xA5C3, 0xFFFF, 0x8001]
        got = await spi.read(4, 0x0B, n=4)
        assert got == [0x1111, 0x2222, 0xA5C3, 0xFFFF], (delay, [hex(g) for g in got])
        assert rsp.commits == 4
        # 4 words read, plus the look-ahead after the last one
        assert [r[:3] for r in rsp.requests] == [(0, 4, 0x0B)] * 5


@cocotb.test()
async def test_refused_read_still_commits(dut):
    """A refused read shifts out zeros; rd_commit still marks the word as clocked."""
    spi, rsp = await setup(dut)
    rsp.refuse.add((4, 0x00))
    got = await spi.read(4, 0x00, n=2)
    assert got == [0, 0] and rsp.commits == 2


@cocotb.test()
async def test_partial_words(dut):
    """CS_n rising mid-word: partial_error, no write request, no read commit."""
    spi, rsp = await setup(dut)
    bits = SpiHost.to_bits([SpiHost.header(0, 7, 0x04), 0x00FF])[:16 + 9]
    await spi.frame_bits(bits)
    assert rsp.partials == 1 and rsp.requests == []
    rsp.regs[(7, 0)] = [0x5045]
    bits = SpiHost.to_bits([SpiHost.header(1, 7, 0x00), 0, 0])[:32 + 5]
    await spi.frame_bits(bits)
    assert rsp.partials == 2 and rsp.commits == 0
    assert len(rsp.requests) == 1 and rsp.requests[0][0] == 0
    # A frame that ends on a word boundary is not partial.
    await spi.write(7, 0x04, 0x0003)
    assert rsp.partials == 2


@cocotb.test()
async def test_header_only_and_back_to_back(dut):
    """A header-only write frame requests nothing; frames back to back keep their own headers."""
    spi, rsp = await setup(dut)
    await spi.frame_bits(SpiHost.to_bits([SpiHost.header(0, 7, 0x02)]))
    assert rsp.requests == [] and rsp.partials == 0
    rsp.regs[(7, 0x01)] = [0x0441]
    await spi.write(0, 0x03, 0x00AA)
    assert await spi.read(7, 0x01) == [0x0441]
    await spi.write(1, 0x0B, 0x0003)
    assert [r[:3] for r in rsp.requests] == [(1, 0, 0x03), (0, 7, 0x01), (0, 7, 0x01), (1, 1, 0x0B)]
