# Programs and toolchain

Programs for the PIO-inspired engine (ISA v4, [docs/isa.md](../docs/isa.md)), the assembler that builds them and the loader that packs them into the instruction memory. The baseline protocols are ported from [pico-examples](https://github.com/raspberrypi/pico-examples) (commit `0d62f75`, BSD-3-Clause, see [LICENSE-pico-examples.txt](LICENSE-pico-examples.txt)). Every edit is listed in the program's header comment and summarized below.

| File | What it is |
| --- | --- |
| `pioasm_x.py` | Assembler: pioasm syntax plus XT forms (`jmp far`, long delays, 13-bit `set`) and EXT mnemonics (`crc`, `crcld`, `crcrd`, `fitrig`); emits 32-bit words. Refuses `irq`, `wait irq`, `out exec`, `mov exec`, `in status` and `mov rxfifo[]`, naming the replacement |
| `loader.py` | Assembles each `.pio` with the defines from its `.page` sidecar, packs programs into pages, relocates JMPs by their offset in a page, fills unused words of a loaded page with a reserved word (running into it faults), and reports each placement's ENTRY_PC, IDLE_PC, wrap and PAGES |
| `host_driver.py` | Host driver logic in Python, standing in for the RP2350 driver: profile and pin settings for each program, CLKDIV with the Pico SDK formula, image loading and verification, FIFO access, and the I2C transaction functions |
| `test_pioasm_x.py` | pytest: encoder check against pioasm, encodings against `test/unit/sm_ref.py`, refusals, relocation, image layout |
| `*.pio` + `.page`, `.opendrain` | Programs and their sidecars |

```sh
python3 programs/pioasm_x.py programs/i2c.pio             # listing
python3 programs/pioasm_x.py -D CPOL=1 -o json programs/spi_cpha0_cs.pio
python3 programs/loader.py -o image.json                    # every program with a .page sidecar
pytest programs/                                            # see below for the pioasm check
```

Conventions the loader relies on: one program per `.pio` file; `public entry_point:` is ENTRY_PC (else the first word); `public idle:` is IDLE_PC (required); `.define PUBLIC cycles_per_bit N` gives the SM cycles per bit for CLKDIV. A `.page` line is `<page> [variant] [NAME=VALUE ...]`, so one source can be placed several times with different defines. An `.opendrain` line is `<out|set|sideset> <index>`.

## Encoder check against pioasm

`test_pioasm_x.py` compares our low 16 bits, wrap, origin, side-set and public symbols with pioasm's JSON output for every program in pico-examples (32 programs match; the 4 that use IRQ are refused) and for each of our ports and their variants. All our ports are plain programs (no XT, no EXT). This checks the encoder against an independent one; it says nothing about behavior. To run it, build pioasm from the Pico SDK and point the test at it:

```sh
git clone --depth 1 https://github.com/raspberrypi/pico-sdk
git clone --depth 1 https://github.com/raspberrypi/pico-examples
cmake -S pico-sdk/tools/pioasm -B pioasm-build -DPIOASM_VERSION_STRING=2.2.0 && make -C pioasm-build
PIOASM=$PWD/pioasm-build/pioasm PICO_EXAMPLES=$PWD/pico-examples pytest programs/
```

Without `PIOASM` and `PICO_EXAMPLES` those tests are skipped.

## Image layout

| Page | Words used | Programs (word offset in page, length) |
| --- | --- | --- |
| 0 | 27 / 32 | i2c (0, 27) |
| 1 | 25 / 32 | spi_mode0 (0, 11), uart_rx (11, 10), uart_tx (21, 4) |
| 2 | 22 / 32 | spi_mode2 (0, 11), spi_mode1 (11, 11) |
| 3 | 11 / 32 | spi_mode3 (0, 11) |

Pages 4 to 15 (384 words) are free for stretch protocols. A profile names one placement (`PAGES` = its page), so the four profiles hold UART TX, UART RX, one SPI mode and I2C; changing SPI mode rewrites the SPI profile and PARK while stopped.

## CLKDIV

`CLKDIV = f_sys / (rate x cycles_per_bit)`, 16.8 with the fraction truncated as the Pico SDK does (`host_driver.clkdiv`). SPI's rate is the SCK frequency.

| Setting | cycles/bit | 60 MHz: INT, FRAC (error) | 48 MHz: INT, FRAC (error) |
| --- | --- | --- | --- |
| UART 115200 | 8 | 65, 26 (+0.004%) | 52, 21 (+0.003%) |
| UART 9600 | 8 | 781, 64 (exact) | 625, 0 (exact) |
| I2C 100 kHz | 32 | 18, 192 (exact) | 15, 0 (exact) |
| I2C 400 kHz | 32 | 4, 176 (exact) | 3, 192 (exact) |
| SPI 1 MHz | 4 | 15, 0 (exact) | 12, 0 (exact) |
| SPI 5 MHz | 4 | 3, 0 (exact) | 2, 102 (+0.065%) |

A non-zero FRAC adds one system cycle (16.7 ns at 60 MHz) of jitter to bit edges.

## Porting edits (for the write-up)

Common to all: `public idle:` marks the idle point for IDLE_PC; `.define PUBLIC cycles_per_bit` feeds the CLKDIV computation; the `% c-sdk` init blocks are replaced by `host_driver.py`, and GPIO set-up becomes the global PIN_EN, PINCFG and PARK registers (pins take their level and direction from park on RESTART). `gpio_pull_up()` becomes a board pull-up.

| Program | Words (original) | Edits |
| --- | --- | --- |
| uart_tx | 4 (4) | Instructions unchanged |
| uart_rx | 10 (9) | `irq 4 rel` becomes `mov isr, ~null` + `push`: a framing error or break pushes 0xFFFFFFFF, while a good frame pushes byte << 24 with bits 23:0 zero (HOST16: byte << 8 or 0xFFFF) |
| spi_cpha0_cs, spi_cpha1_cs | 11 each (8 each) | (1) `jmp !osre bitloop` relied on RP2350 background autopull; ours refills only inside an OUT, so it becomes `mov y, status` (STATUS_SEL TX, STATUS_N 1) + `jmp !y bitloop`, which keeps CSn low while TX holds another word. Back-to-back words gain one SCK-idle cycle. (2) `mov x, y` becomes `set x, n_bits - 2`: n_bits is fixed at assembly (default 8) and must equal the autopull/autopush thresholds. (3) The host's `pio_sm_exec(set x / set y)` becomes a start-up block at ENTRY_PC. (4) CPOL by GPIO output inversion becomes a define: side-set literals are written `(v ^ CPOL)` and assembled twice. |
| i2c | 27 (18 + 4 set_scl_sda) | (1) `out exec` becomes routine dispatch. The four set_scl_sda instructions are now fixed START, STOP and RSTART routines in the program, the Instr field of a TX word holds the routine's in-page address, and `mov pc, x` jumps there. (2) `irq wait 0 rel` becomes `mov isr, ~null` + `push` (0xFFFFFFFF; data bytes are 0 to 255), then a `jmp` to itself. The host recovers with CTRL {RESTART, ENABLE} and a STOP. (3) OE inversion becomes open-drain pins (`i2c.opendrain`, DIR from park), so pindirs writes become pin writes with the same literals. (4) Autopush stays on, because the register map refuses profile writes while running; the host discards the echoes of written bytes. |

Behavior inherited unchanged from the originals: the I2C START/STOP/RSTART routines (pico's set_scl_sda table) do not wait for SCL, so a target that stretches the clock after an ACK can turn a STOP into a plain SDA edge. Clock stretching inside bytes works (`wait 1 pin, 1`). Only the uart_rx program is ported; uart_rx_mini is not.

## Verification

- `test/unit/test_programs_sm.py` (in `make BENCH=pio_sm`): each program on `pio_sm` with the real SRAM model, in lockstep with the reference model every cycle (PC, registers, FIFOs, pin latches), with device models from `test/unit/protocol_models.py` judging the pins: UART TX decode, UART RX with a framing error and a break, SPI in all four modes with CSn held across words, and I2C writes, a repeated-START read with clock stretching, and NAK, halt and recovery.
- `test/test_programs.py` (in `make BENCH=tt`, and gate level with `GATES=yes`): the same programs through the chip's real host SPI pins, using `host_driver.py`. Covers image load and readback, UART TX at 115200 from 60 MHz, UART RX with error flags, the four SPI modes, I2C at 400 kHz with stretching plus the NAK recovery, I2C timing at 100 kHz, and switching protocols with park levels held. Every cycle it checks that no open-drain pin is driven high.
