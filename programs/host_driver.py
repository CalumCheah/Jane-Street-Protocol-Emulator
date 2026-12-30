"""Host driver for the PIO-inspired engine, in Python.

This is the driver logic the RP2350 runs, written against an abstract link
so the cocotb benches can drive the real chip pins with it (test/test_programs.py).
It replaces the % c-sdk blocks of the pico-examples programs and the
transaction functions of pio_i2c.c and pio_spi.c, with the edits our ISA
needs (programs/*.pio headers list them):

- Configuration is pure: *_profile() returns profile fields (the names of
  profile_t, as in test/unit/sm_ref.py), *_pins() adds a protocol's pins to a
  PinPlan (PIN_EN, PINCFG and PARK are global and written while stopped).
- CLKDIV comes from the system clock and the program's `cycles_per_bit`
  define, with the Pico SDK's formula (16.8, fraction truncated).
- Engine wraps a link with `async wr(bank, addr, *words)` and
  `async rd(bank, addr, n=1) -> list` (16-bit register transfers,
  docs/rtl-modules/register_map.md).
- I2c sends routine addresses instead of instructions (no OUT EXEC), keeps
  autopush on and discards the echoes of written bytes, and recovers from an
  unexpected NAK, which the program reports as the word 0xFFFF in RX, with
  CTRL {RESTART, ENABLE} followed by a STOP.
"""

from dataclasses import dataclass
from fractions import Fraction

# ---------------------------------------------------------------------------
# Registers (docs/rtl-modules/register_map.md)
# ---------------------------------------------------------------------------
BANK_SM, BANK_GLOBAL = 4, 7
# SM bank
STATUS, CLEAR, FDEBUG, TXF, RXF, DEBUG_PC = 0x00, 0x01, 0x02, 0x0A, 0x0B, 0x0C
# global bank
ID, INFO, CTRL, PIN_EN, PINCFG, IRQ_EN, HOST_ERR = 0x00, 0x01, 0x02, 0x04, 0x05, 0x06, 0x07
IMEM_ADDR, IMEM_DATA, PAGE_STATUS, PARK = 0x08, 0x09, 0x0A, 0x0B
CHIP_ID = 0x5045
STOPPED, RUNNING, FAULTED = 0, 1, 3
FIFO_DEPTH = 4

# Profile register addresses in banks 0 to 3
P_ENTRY_PC, P_CLKDIV_INT, P_CLKDIV_FRAC, P_WRAP_BOTTOM = 0x02, 0x03, 0x04, 0x05
P_SHIFTCTRL, P_PINCTRL, P_PINCTRL2, P_EXECCTRL2 = 0x06, 0x07, 0x08, 0x09
P_WRAP_TOP, P_PAGES, P_IDLE_PC = 0x0A, 0x0B, 0x0C

# (register, field, lsb, width)
PROFILE_LAYOUT = [
    (P_ENTRY_PC, "entry_pc", 0, 9),
    (P_CLKDIV_INT, "clkdiv_int", 0, 16),
    (P_CLKDIV_FRAC, "clkdiv_frac", 0, 8),
    (P_WRAP_BOTTOM, "wrap_bottom", 0, 9),
    (P_WRAP_TOP, "wrap_top", 0, 9),
    (P_PAGES, "pages", 0, 16),
    (P_IDLE_PC, "idle_pc", 0, 9),
    (P_SHIFTCTRL, "autopush", 0, 1), (P_SHIFTCTRL, "autopull", 1, 1),
    (P_SHIFTCTRL, "in_shiftdir", 2, 1), (P_SHIFTCTRL, "out_shiftdir", 3, 1),
    (P_SHIFTCTRL, "push_thresh", 4, 5), (P_SHIFTCTRL, "pull_thresh", 9, 5),
    (P_SHIFTCTRL, "fjoin_tx", 14, 1), (P_SHIFTCTRL, "fjoin_rx", 15, 1),
    (P_PINCTRL, "out_base", 0, 3), (P_PINCTRL, "out_count", 3, 4),
    (P_PINCTRL, "set_base", 7, 3), (P_PINCTRL, "set_count", 10, 4),
    (P_PINCTRL2, "sideset_base", 0, 3), (P_PINCTRL2, "sideset_count", 3, 3),
    (P_PINCTRL2, "in_base", 6, 3),
    (P_EXECCTRL2, "side_en", 0, 1), (P_EXECCTRL2, "side_pindir", 1, 1),
    (P_EXECCTRL2, "status_sel", 2, 1), (P_EXECCTRL2, "status_n", 3, 4),
    (P_EXECCTRL2, "host16", 7, 1), (P_EXECCTRL2, "jmp_pin", 8, 3),
]

# Reset values of profile_t (docs/rtl-modules/pkg_pio_pkg.md)
PROFILE_DEFAULTS = dict({f: 0 for _, f, _, _ in PROFILE_LAYOUT},
                        clkdiv_int=1, pages=1, wrap_top=511, in_shiftdir=1, out_shiftdir=1)


def profile_registers(fields):
    """Profile fields -> [(address, 16-bit value)] in address order."""
    cfg = dict(PROFILE_DEFAULTS)
    unknown = set(fields) - set(cfg)
    if unknown:
        raise ValueError(f"unknown profile fields {sorted(unknown)}")
    cfg.update(fields)
    regs = {}
    for addr, name, lsb, width in PROFILE_LAYOUT:
        v = cfg[name]
        if not 0 <= v < (1 << width):
            raise ValueError(f"{name} = {v} does not fit {width} bits")
        regs[addr] = regs.get(addr, 0) | (v << lsb)
    return sorted(regs.items())


def threshold(n):
    """Shift threshold field: 32 is encoded as 0."""
    if not 1 <= n <= 32:
        raise ValueError("threshold must be 1 to 32")
    return n & 31


# ---------------------------------------------------------------------------
# Clock divider (the Pico SDK's pio_calculate_clkdiv_from_float, exact)
# ---------------------------------------------------------------------------
def clkdiv(f_sys, f_sm):
    """(CLKDIV_INT, CLKDIV_FRAC) for an SM clock of f_sm from f_sys: the
    fraction is truncated to 1/256 as the SDK does by default. A divider
    of 65536 is INT 0."""
    div = Fraction(f_sys) / Fraction(f_sm)
    if not 1 <= div <= 65536:
        raise ValueError(f"divider {float(div)} is outside 1 to 65536")
    whole = int(div)
    frac = int((div - whole) * 256)
    return whole & 0xFFFF, frac


def sm_hz(f_sys, div_int, div_frac):
    """Average SM clock for a divider."""
    return Fraction(f_sys) / (Fraction(div_int or 65536) + Fraction(div_frac, 256))


def placed_fields(placed):
    """Profile fields that come from where the loader put the program."""
    return {"entry_pc": placed.entry_pc, "idle_pc": placed.idle_pc,
            "wrap_bottom": placed.wrap_bottom, "wrap_top": placed.wrap_top,
            "pages": placed.pages}


def sideset_fields(placed, base):
    p = placed.program
    return {"sideset_base": base, "sideset_count": p.sideset_count,
            "side_en": int(p.sideset_opt), "side_pindir": int(p.sideset_pindirs)}


def _div_fields(placed, f_sys, rate, div):
    if div is None:
        div = clkdiv(f_sys, rate * placed.define("cycles_per_bit"))
    return {"clkdiv_int": div[0], "clkdiv_frac": div[1]}


# ---------------------------------------------------------------------------
# Pins (global: PIN_EN, PINCFG, PARK; written while stopped)
# ---------------------------------------------------------------------------
@dataclass
class PinPlan:
    pin_en: int = 0
    od: int = 0
    sync_bypass: int = 0
    park_en: int = 0
    park_val: int = 0

    def pin(self, n, drive=None, od=False, bypass=False):
        """Claim pin n. drive: None input, else the park level it drives."""
        b = 1 << n
        self.pin_en |= b
        self.od = (self.od | b) if od else (self.od & ~b)
        self.sync_bypass = (self.sync_bypass | b) if bypass else (self.sync_bypass & ~b)
        self.park_en = (self.park_en | b) if drive is not None else (self.park_en & ~b)
        self.park_val = (self.park_val | b) if drive else (self.park_val & ~b)
        return self

    @property
    def pincfg(self):
        return (self.sync_bypass << 8) | self.od

    @property
    def park(self):
        return (self.park_val << 8) | self.park_en


def opendrain_pins(placed, fields):
    """Absolute pins the program's .opendrain sidecar names."""
    base = {"out": fields.get("out_base", 0), "set": fields.get("set_base", 0),
            "sideset": fields.get("sideset_base", 0)}
    return sorted({(base[m] + i) % 8 for m, i in placed.opendrain})


# ---------------------------------------------------------------------------
# Per-program configuration (the pico-examples *_program_init functions)
# ---------------------------------------------------------------------------
def uart_tx_profile(placed, pin, baud=None, f_sys=None, div=None):
    """uart_tx: OUT and side-set on TX, OUT right without autopull, TX join."""
    f = placed_fields(placed)
    f.update(sideset_fields(placed, pin))
    f.update(_div_fields(placed, f_sys, baud, div))
    f.update(out_base=pin, out_count=1, out_shiftdir=1, autopull=0, fjoin_tx=1, host16=1)
    return f


def uart_tx_pins(plan, pin):
    return plan.pin(pin, drive=1)                    # TX idles high


def uart_rx_profile(placed, pin, baud=None, f_sys=None, div=None):
    """uart_rx: IN and JMP pin on RX, IN right without autopush, RX join."""
    f = placed_fields(placed)
    f.update(_div_fields(placed, f_sys, baud, div))
    f.update(in_base=pin, jmp_pin=pin, in_shiftdir=1, autopush=0, fjoin_rx=1, host16=1)
    return f


def uart_rx_pins(plan, pin):
    return plan.pin(pin)                             # input, board pull-up


UART_RX_ERROR = 0xFFFF       # flagged word as read with HOST16 ([31:16])


def uart_rx_decode(halfword):
    """HOST16 RX word -> byte, or None for a framing error or break."""
    if halfword == UART_RX_ERROR:
        return None
    assert halfword & 0xFF == 0, f"uart_rx: unexpected word {halfword:#06x}"
    return halfword >> 8


def spi_profile(placed, sck, mosi, miso, rate=None, f_sys=None, div=None):
    """spi_cpha0_cs / spi_cpha1_cs: SCK and CSn = SCK + 1 on side-set, MOSI on
    OUT, MISO on IN, MSB first, autopull and autopush at n_bits, and the TX
    level for `mov y, status` (STATUS_SEL TX, STATUS_N 1)."""
    n = placed.define("n_bits")
    f = placed_fields(placed)
    f.update(sideset_fields(placed, sck))
    f.update(_div_fields(placed, f_sys, rate, div))
    f.update(out_base=mosi, out_count=1, in_base=miso, out_shiftdir=0, in_shiftdir=0,
             autopull=1, autopush=1, pull_thresh=threshold(n), push_thresh=threshold(n),
             status_sel=0, status_n=1, host16=1)
    return f


def spi_pins(plan, placed, sck, mosi, miso):
    cpol = placed.define("CPOL")
    plan.pin(sck, drive=cpol).pin((sck + 1) % 8, drive=1).pin(mosi, drive=0)
    return plan.pin(miso, bypass=True)               # MISO is clocked by our SCK


def spi_encode(placed, value):
    """A frame for TXF with HOST16 (OUT shifts left: data in [31:16])."""
    n = placed.define("n_bits")
    if n > 16:
        raise ValueError("HOST16 carries frames of up to 16 bits")
    return (value << (16 - n)) & 0xFFFF


def spi_decode(placed, halfword):
    """RXF with HOST16 (IN shifts left: [15:0]) -> received frame."""
    return halfword & ((1 << placed.define("n_bits")) - 1)


def i2c_profile(placed, sda, scl, rate=None, f_sys=None, div=None):
    """i2c: SDA on OUT, SET, IN 0 and JMP pin; SCL on side-set and IN 1;
    OUT left with autopull at 16, IN left with autopush at 8 (always on)."""
    if scl != (sda + 1) % 8:
        raise ValueError("SCL must be SDA + 1 (for the WAIT mapping)")
    f = placed_fields(placed)
    f.update(sideset_fields(placed, scl))
    f.update(_div_fields(placed, f_sys, rate, div))
    f.update(out_base=sda, out_count=1, set_base=sda, set_count=1, in_base=sda, jmp_pin=sda,
             out_shiftdir=0, in_shiftdir=0, autopull=1, pull_thresh=16, autopush=1,
             push_thresh=8, host16=1)
    return f


def i2c_pins(plan, placed, sda, scl):
    fields = {"set_base": sda, "out_base": sda, "sideset_base": scl}
    od = opendrain_pins(placed, fields)
    assert od == sorted({sda, scl}), od
    for p in od:
        plan.pin(p, drive=1, od=True)                # released while parked
    return plan


# ---------------------------------------------------------------------------
# Link-level driver
# ---------------------------------------------------------------------------
class HostError(Exception):
    pass


class Engine:
    """The chip as the host sees it. `link` provides async wr and rd."""

    def __init__(self, link):
        self.link = link

    async def wr(self, bank, addr, *words):
        await self.link.wr(bank, addr, *words)

    async def rd(self, bank, addr, n=1):
        got = await self.link.rd(bank, addr, n)
        return got if n > 1 else got[0]

    async def host_err(self):
        v = await self.rd(BANK_GLOBAL, HOST_ERR)
        return v & 1, (v >> 4) & 15

    async def check(self, what):
        e = await self.host_err()
        if e != (0, 0):
            raise HostError(f"{what}: HOST_ERR {e}")

    async def status(self):
        v = await self.rd(BANK_SM, STATUS)
        return {"state": v & 3, "stalled": (v >> 2) & 1, "idle": (v >> 3) & 1,
                "profile": (v >> 4) & 3, "fault": (v >> 6) & 3,
                "tx_level": (v >> 8) & 15, "rx_level": (v >> 12) & 15}

    async def load(self, image, verify=True):
        """Write every loaded page, in whole pages, then check LOADED."""
        for pg in image.pages:
            await self.wr(BANK_GLOBAL, IMEM_ADDR, pg * 32)
            halves = []
            for w in image.page_words(pg):
                halves += [w >> 16, w & 0xFFFF]
            await self.wr(BANK_GLOBAL, IMEM_DATA, *halves)
        await self.check("IMEM load")
        loaded = await self.rd(BANK_GLOBAL, PAGE_STATUS)
        if loaded & image.loaded != image.loaded:
            raise HostError(f"PAGE_STATUS {loaded:#06x}, expected pages {image.loaded:#06x}")
        if verify:
            for pg in image.pages:
                await self.wr(BANK_GLOBAL, IMEM_ADDR, pg * 32)
                got = await self.rd(BANK_GLOBAL, IMEM_DATA, 64)
                words = [(got[2 * i] << 16) | got[2 * i + 1] for i in range(32)]
                if words != image.page_words(pg):
                    raise HostError(f"page {pg} reads back differently")
            await self.check("IMEM verify")

    async def set_pins(self, plan):
        await self.wr(BANK_GLOBAL, PIN_EN, plan.pin_en)
        await self.wr(BANK_GLOBAL, PINCFG, plan.pincfg)
        await self.wr(BANK_GLOBAL, PARK, plan.park)
        await self.check("pins")

    async def set_profile(self, slot, fields):
        for addr, value in profile_registers(fields):
            await self.wr(slot, addr, value)
        await self.check(f"profile {slot}")

    async def ctrl(self, enable=1, restart=1, profile=0):
        await self.wr(BANK_GLOBAL, CTRL, enable | (restart << 1) | (profile << 4))

    async def start(self, profile, preload=()):
        """RESTART into `profile` (flushes both FIFOs), optionally preload TX,
        then ENABLE."""
        if preload:
            await self.ctrl(enable=0, restart=1, profile=profile)
            await self.wr(BANK_SM, TXF, *preload)
            await self.ctrl(enable=1, restart=0, profile=profile)
        else:
            await self.ctrl(enable=1, restart=1, profile=profile)
        await self.check("CTRL")

    async def stop(self):
        await self.wr(BANK_GLOBAL, CTRL, 0)

    async def put(self, *words):
        """Write TX words, waiting for room (STATUS TX level)."""
        words = list(words)
        while words:
            room = FIFO_DEPTH - (await self.status())["tx_level"]
            if room > 0:
                await self.wr(BANK_SM, TXF, *words[:room])
                words = words[room:]

    async def get(self, n, timeout=200):
        """Read n RX words, waiting for them (STATUS RX level)."""
        out = []
        polls = 0
        while len(out) < n:
            lvl = (await self.status())["rx_level"]
            if lvl:
                k = min(lvl, n - len(out))
                got = await self.rd(BANK_SM, RXF, k)
                out += got if k > 1 else [got]
                polls = 0
            else:
                polls += 1
                if polls > timeout:
                    raise HostError(f"RX: {len(out)} of {n} words")
        return out


# ---------------------------------------------------------------------------
# I2C (pio_i2c.c with our edits)
# ---------------------------------------------------------------------------
I2C_ICOUNT_LSB, I2C_FINAL_LSB, I2C_DATA_LSB, I2C_NAK_LSB = 10, 9, 1, 0
I2C_ERROR = 0xFFFF            # the flagged word, as read with HOST16 ([15:0])


def i2c_routine_word(placed, routine):
    """TX word that runs the START, STOP or RSTART routine: its in-page
    address in the Instr field (was: an escape count plus instructions)."""
    addr = placed.symbols[routine] % 32
    assert addr, "a routine at in-page address 0 would read as a data record"
    return addr << I2C_ICOUNT_LSB


def i2c_data_word(byte, final=False, nak=True):
    return (byte << I2C_DATA_LSB) | (int(final) << I2C_FINAL_LSB) | (int(nak) << I2C_NAK_LSB)


class I2c:
    """Transaction-level driver. Profile `slot` must hold i2c_profile()."""

    def __init__(self, engine, placed, slot):
        self.e, self.p, self.slot = engine, placed, slot
        self.error = False

    async def _put(self, *words):
        """Queue TX words, draining RX as it goes (autopush is always on, so
        every byte clocked, written or read, lands in RX). Returns the RX
        words read meanwhile."""
        got, words = [], list(words)
        while words:
            st = await self.e.status()
            if st["rx_level"]:
                got += await self._read(st["rx_level"])
            room = FIFO_DEPTH - st["tx_level"]
            if room > 0 and not self.error:
                await self.e.wr(BANK_SM, TXF, *words[:room])
                words = words[room:]
            elif self.error:
                break
        return got

    async def _read(self, n):
        r = await self.e.rd(BANK_SM, RXF, n)
        r = r if n > 1 else [r]
        if I2C_ERROR in r:
            self.error = True
            r = r[:r.index(I2C_ERROR)]
        return r

    async def start(self):
        return await self._put(i2c_routine_word(self.p, "start"))

    async def stop(self):
        return await self._put(i2c_routine_word(self.p, "stop"))

    async def repstart(self):
        return await self._put(i2c_routine_word(self.p, "rstart"))

    async def wait_idle(self, limit=400):
        """Until the SM is stalled at IDLE_PC with TX empty, or reported a NAK.
        Returns RX words read meanwhile."""
        got = []
        for _ in range(limit):
            st = await self.e.status()
            if st["rx_level"]:
                got += await self._read(st["rx_level"])
            if self.error or (st["idle"] and st["tx_level"] == 0 and st["rx_level"] == 0):
                return got
        raise HostError("I2C: not idle")

    async def resume_after_error(self):
        """pio_i2c_resume_after_error: RESTART flushes the FIFOs and starts
        at ENTRY_PC (was: drain TX, exec a JMP, clear the IRQ)."""
        await self.e.ctrl(enable=1, restart=1, profile=self.slot)
        self.error = False

    async def _finish(self):
        await self.stop()
        await self.wait_idle()
        if self.error:
            await self.resume_after_error()
            await self.stop()
            await self.wait_idle()
            return -1
        return 0

    async def write_blocking(self, addr, data):
        """START, address + W, data bytes (the last one Final), STOP. Returns
        0, or -1 after a NAK (and recovers)."""
        self.error = False
        await self.start()
        words = [i2c_data_word(addr << 1)]
        words += [i2c_data_word(b, final=(i == len(data) - 1)) for i, b in enumerate(data)]
        await self._put(*words)
        return await self._finish()

    async def read_blocking(self, addr, n):
        """START, address + R, n bytes (ACK all but the last), STOP.
        Returns (0 or -1, bytes)."""
        self.error = False
        await self.start()
        words = [i2c_data_word((addr << 1) | 1)]
        words += [i2c_data_word(0xFF, final=(i == n - 1), nak=(i == n - 1)) for i in range(n)]
        got = await self._put(*words)
        got += await self.wait_idle()
        err = await self._finish()
        data = [w & 0xFF for w in got[1:]]          # first: echo of the address byte
        return err, data

    async def write_read(self, addr, wdata, n):
        """START, address + W, wdata, repeated START, address + R, n bytes, STOP."""
        self.error = False
        await self.start()
        words = [i2c_data_word(addr << 1)] + [i2c_data_word(b) for b in wdata]
        got = await self._put(*words)
        got += await self.repstart()
        words = [i2c_data_word((addr << 1) | 1)]
        words += [i2c_data_word(0xFF, final=(i == n - 1), nak=(i == n - 1)) for i in range(n)]
        got += await self._put(*words)
        got += await self.wait_idle()
        err = await self._finish()
        skip = 1 + len(wdata) + 1                   # echoes of addr W, wdata, addr R
        return err, [w & 0xFF for w in got[skip:]]
