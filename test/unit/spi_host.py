"""Bit-banged SPI host for the cocotb benches (mode 0, MSB first).

SCK runs at clk / (2 * half): half = 6 gives clk / 12, the fastest rate the
host link supports (docs/rtl-modules/host_spi.md). The host drives MOSI while
SCK is low, samples MISO on the rising edge, and changes nothing on the
falling edge, as an SPI mode 0 controller does. Signals change on falling
clk edges so the chip's synchronizers never see a race with the clock.

Frame format: 16-bit header ([15] 1 read / 0 write, [14:12] bank,
[11:8] reserved, [7:0] register), then 16-bit words; a read has 16 dummy
bits after the header.
"""

from cocotb.triggers import ClockCycles, FallingEdge


class SpiHost:
    def __init__(self, clk, sck, mosi, cs_n, miso, half=6):
        """sck, mosi, cs_n are writable handles, miso a readable one, or
        callables (value) / () for bit fields of a wider port."""
        self.clk = clk
        self._sck, self._mosi, self._cs, self._miso = sck, mosi, cs_n, miso
        self.half = half

    # -- pin access (handles or callables) --
    @staticmethod
    def _set(h, v):
        if callable(h):
            h(v)
        else:
            h.value = v

    def _get_miso(self):
        return self._miso() if callable(self._miso) else int(self._miso.value)

    async def idle(self):
        self._set(self._sck, 0)
        self._set(self._mosi, 0)
        self._set(self._cs, 1)

    async def _wait(self, n):
        await ClockCycles(self.clk, n)
        await FallingEdge(self.clk)

    async def frame_bits(self, bits, gap=4):
        """Clock out `bits` (list of 0/1) in one frame; return the MISO bits
        sampled on each rising edge. The frame may end mid-word."""
        await FallingEdge(self.clk)
        self._set(self._cs, 0)
        await self._wait(self.half)
        got = []
        for b in bits:
            self._set(self._mosi, b)
            await self._wait(self.half)
            got.append(self._get_miso())
            self._set(self._sck, 1)
            await self._wait(self.half)
            self._set(self._sck, 0)
        await self._wait(self.half)
        self._set(self._cs, 1)
        self._set(self._mosi, 0)
        await self._wait(self.half * 2 + gap)
        return got

    @staticmethod
    def to_bits(words):
        return [(w >> (15 - i)) & 1 for w in words for i in range(16)]

    @staticmethod
    def to_words(bits):
        return [int("".join(str(b) for b in bits[i:i + 16]), 2) for i in range(0, len(bits) - 15, 16)]

    @staticmethod
    def header(read, bank, addr, rsvd=0):
        return (read << 15) | (bank << 12) | (rsvd << 8) | addr

    async def write(self, bank, addr, words, rsvd=0):
        words = words if isinstance(words, (list, tuple)) else [words]
        await self.frame_bits(self.to_bits([self.header(0, bank, addr, rsvd)] + list(words)))

    async def read(self, bank, addr, n=1, rsvd=0):
        bits = self.to_bits([self.header(1, bank, addr, rsvd), 0] + [0] * n)
        got = await self.frame_bits(bits)
        return self.to_words(got[32:])
