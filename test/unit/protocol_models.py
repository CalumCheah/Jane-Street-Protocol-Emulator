"""Protocol devices and line decoders for the program benches.

Each device sees the bus once per system clock: step(level) takes the
8-bit bus level of this cycle (what the pins read: our drive, the device's
drive, else the board pull-up) and returns (en, val), the device's drive for
the next cycle. A device only drives the pins it owns. They judge the
ported programs as a real device would, from the pins alone, and record what
they saw so tests can compare it with what the host sent.

Used by unit/test_programs_sm.py (pins from the reference model's latches)
and test_programs.py (pins from the chip's pads, through tb.v).
"""


def bit(v, n):
    return (v >> n) & 1


class Bus:
    """Board model: open-drain wired-AND with pull-ups, as tb.v does it."""

    def __init__(self, devices=()):
        self.devices = list(devices)
        self.en = self.val = 0

    def level(self, chip_oe, chip_out):
        lvl = 0
        for p in range(8):
            if bit(chip_oe, p):
                v = bit(chip_out, p)
            elif bit(self.en, p):
                v = bit(self.val, p)
            else:
                v = 1
            lvl |= v << p
        return lvl

    def step(self, level):
        en = val = 0
        for d in self.devices:
            e, v = d.step(level)
            assert not (en & e), "two devices drive the same pin"
            en |= e
            val |= v & e
        self.en, self.val = en, val
        return en, val


def chip_drive(out_q, dir_q, pin_en, od):
    """(oe, out) at the pads for given latches (gpio_fabric stages 1 and 2,
    running, no injector)."""
    oe = dir_q & pin_en
    oe &= ~(od & out_q) & 0xFF
    return oe, out_q & ~od & 0xFF


# ---------------------------------------------------------------------------
# UART
# ---------------------------------------------------------------------------
class LineRecorder:
    """Records one pin's level every cycle."""

    def __init__(self, pin):
        self.pin, self.levels = pin, []

    def step(self, level):
        self.levels.append(bit(level, self.pin))
        return 0, 0


def uart_decode(levels, bit_cycles, idle=1):
    """8N1 frames in a level list, sampled at the middle of each bit, with a
    fractional bit period. Returns (bytes, framing_errors)."""
    out, errors, i = [], 0, 1
    n = len(levels)
    while i < n:
        if levels[i - 1] == idle and levels[i] != idle:
            start = i
            mid = lambda k: int(start + (k + 0.5) * bit_cycles)  # noqa: E731
            if mid(9) >= n:
                break
            assert levels[mid(0)] != idle, f"start bit at {start} too short"
            b = sum(levels[mid(k + 1)] << k for k in range(8))
            if levels[mid(9)] != idle:
                errors += 1
            out.append(b)
            i = int(start + 9.5 * bit_cycles)
            while i < n and levels[i] != idle:
                i += 1
        i += 1
    return out, errors


def edge_times(levels):
    return [i for i in range(1, len(levels)) if levels[i] != levels[i - 1]]


class UartSource:
    """Device transmitter driving `pin` (push-pull). frames: list of
    ("byte", b), ("ferr", b) (stop bit low) or ("break", n_bits)."""

    def __init__(self, pin, bit_cycles, frames, lead=20, gap=3):
        self.pin = pin
        lv = [1] * lead
        for kind, v in frames:
            if kind == "break":
                bits = [0] * v + [1]
            else:
                bits = [0] + [(v >> k) & 1 for k in range(8)] + [0 if kind == "ferr" else 1]
            t0 = len(lv)
            for k, b in enumerate(bits):
                end = int(round(t0 + (k + 1) * bit_cycles))
                lv += [b] * (end - len(lv))
            lv += [1] * int(gap * bit_cycles)
        self.levels, self.t = lv, 0

    @property
    def done(self):
        return self.t >= len(self.levels)

    def step(self, level):
        v = self.levels[self.t] if self.t < len(self.levels) else 1
        self.t += 1
        return 1 << self.pin, v << self.pin


# ---------------------------------------------------------------------------
# SPI
# ---------------------------------------------------------------------------
class SpiDevice:
    """SPI target for mode (cpol, cpha), MSB first, n_bits per word. Replies
    with reply(i) for the i-th word overall. Records one list of
    (mosi word, miso word) per chip-select frame in `frames`."""

    def __init__(self, sck, cs, mosi, miso, cpol, cpha, n_bits=8, reply=None):
        self.sck, self.cs, self.mosi, self.miso = sck, cs, mosi, miso
        self.cpol, self.cpha, self.n = cpol, cpha, n_bits
        self.reply = reply or (lambda i: (0xA5 + 37 * i) & ((1 << n_bits) - 1))
        self.prev = None
        self.frames, self.errors = [], []
        self.words_out = 0
        self._bits = []            # MISO bits queued
        self.out = 1
        self.shift = self.count = 0
        self.cur = None            # current frame
        self._sent = []            # reply words started, in order

    def _next_bit(self):
        if not self._bits:
            w = self.reply(self.words_out)
            self.words_out += 1
            self._sent.append(w)
            self._bits = [(w >> (self.n - 1 - k)) & 1 for k in range(self.n)]
        self.out = self._bits.pop(0)

    def step(self, level):
        sck, cs, mosi = bit(level, self.sck), bit(level, self.cs), bit(level, self.mosi)
        if self.prev is None:
            self.prev = (sck, cs)
        psck, pcs = self.prev
        self.prev = (sck, cs)
        if pcs and not cs:                       # select
            if sck != self.cpol:
                self.errors.append(f"SCK {sck} at CSn fall, CPOL {self.cpol}")
            self.cur, self.shift, self.count = [], 0, 0
            self._bits, self._sent, self.words_out = [], [], self.words_out
            self._received = 0
            if self.cpha == 0:
                self._next_bit()
        elif not pcs and not cs and sck != psck:
            leading = psck == self.cpol
            if leading == (self.cpha == 0):      # sampling edge
                self.shift = ((self.shift << 1) | mosi) & ((1 << self.n) - 1)
                self.count += 1
                if self.count == self.n:
                    self.cur.append((self.shift, self._sent[len(self.cur)]))
                    self.shift = self.count = 0
            else:                                # shifting edge
                self._next_bit()
        elif not pcs and cs:                     # deselect
            if self.count:
                self.errors.append(f"CSn rose after {self.count} bits of a word")
            if sck != self.cpol:
                self.errors.append(f"SCK {sck} at CSn rise, CPOL {self.cpol}")
            self.frames.append(self.cur)
            self.cur = None
            if self._bits and self.cpha == 0:    # the unused look-ahead word
                self.words_out -= 1
            self._bits = []
        elif cs and sck != psck:
            self.errors.append("SCK moved with CSn high")
        en = 1 << self.miso
        return (en, self.out << self.miso) if not cs else (0, 0)


# ---------------------------------------------------------------------------
# I2C
# ---------------------------------------------------------------------------
class I2cDevice:
    """I2C target at a 7-bit address with a 256-byte register file, as small
    EEPROMs and sensors work: the first byte written after the address sets
    the register pointer, later bytes write and advance it, and reads return
    from the pointer. Once addressed, it optionally stretches SCL low for
    `stretch` cycles after every falling edge inside a data byte, and with
    stretch_ack also after the edge that ends the ACK bit. The ported i2c program waits for SCL inside
    bytes only: its START/STOP routines (pico's set_scl_sda table) do not
    wait, as in the original. Records events: "S", "Sr", "P", ("addr", a, rw, ack),
    ("w", byte, ack), ("r", byte, master_ack)."""

    def __init__(self, sda, scl, addr, stretch=0, stretch_ack=False, nak_writes_after=None):
        self.sda, self.scl, self.addr = sda, scl, addr
        self.stretch, self.stretch_ack = stretch, stretch_ack
        self.nak_writes_after = nak_writes_after
        self.mem = [0] * 256
        self.ptr = 0
        self.events, self.errors = [], []
        self.prev = None
        self.mode = "idle"          # idle, addr, write, read, ignore
        self.phase = None           # rx, ack_out, tx, ack_in
        self.byte = self.nbits = 0
        self.sda_low = False
        self.hold = 0
        self.first_write = True
        self.writes = 0
        self.master_ack = False
        self.scl_rises = []
        self.t = 0

    def _tx_load(self):
        self.byte = self.mem[self.ptr]
        self.ptr = (self.ptr + 1) & 0xFF
        self.nbits = 0
        self.phase = "tx"
        self.sda_low = not (self.byte >> 7) & 1

    def step(self, level):
        sda, scl = bit(level, self.sda), bit(level, self.scl)
        if self.prev is None:
            self.prev = (sda, scl)
        psda, pscl = self.prev
        self.prev = (sda, scl)
        self.t += 1
        if self.hold:
            self.hold -= 1
        if scl and pscl and sda != psda:
            if not sda:                                   # START
                self.events.append("S" if self.mode == "idle" else "Sr")
                self.mode, self.phase, self.byte, self.nbits = "addr", "rx", 0, 0
                self.sda_low = False
            else:                                         # STOP
                self.events.append("P")
                self.mode, self.phase, self.sda_low = "idle", None, False
        elif scl and not pscl:                            # rising
            self.scl_rises.append(self.t)
            if self.phase == "rx":
                self.byte = (self.byte << 1) | sda
                self.nbits += 1
            elif self.phase == "ack_in":
                self.master_ack = not sda
        elif pscl and not scl:                            # falling
            # Only the addressed target stretches: inside its data bytes, and
            # with stretch_ack also after the ACK bit.
            if self.stretch and self.mode in ("write", "read") and \
                    (self.phase in ("rx", "tx") or self.stretch_ack):
                self.hold = self.stretch
            if self.phase == "rx" and self.nbits == 8:
                if self.mode == "addr":
                    a, rw = self.byte >> 1, self.byte & 1
                    ack = a == self.addr
                    self.events.append(("addr", a, rw, ack))
                    if ack:
                        self.mode = "read" if rw else "write"
                        self.first_write = True
                        self.phase, self.sda_low = "ack_out", True
                    else:
                        self.mode, self.phase = "ignore", None
                else:
                    ack = self.nak_writes_after is None or self.writes < self.nak_writes_after
                    self.events.append(("w", self.byte, ack))
                    self.writes += 1
                    if self.first_write:
                        self.ptr, self.first_write = self.byte, False
                    else:
                        self.mem[self.ptr] = self.byte
                        self.ptr = (self.ptr + 1) & 0xFF
                    self.phase, self.sda_low = ("ack_out", True) if ack else (None, False)
                    if not ack:
                        self.mode = "ignore"
            elif self.phase == "ack_out":                 # end of our ACK bit
                self.sda_low = False
                if self.mode == "read":
                    self._tx_load()
                else:
                    self.phase, self.byte, self.nbits = "rx", 0, 0
            elif self.phase == "tx":
                self.nbits += 1
                if self.nbits == 8:
                    self.phase, self.sda_low = "ack_in", False
                else:
                    self.sda_low = not (self.byte >> (7 - self.nbits)) & 1
            elif self.phase == "ack_in":
                self.events.append(("r", self.byte, self.master_ack))
                if self.master_ack:
                    self._tx_load()
                else:
                    self.mode, self.phase = "ignore", None
        en = ((1 << self.sda) if self.sda_low else 0) | ((1 << self.scl) if self.hold else 0)
        return en, 0
