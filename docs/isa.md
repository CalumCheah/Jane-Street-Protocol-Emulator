---
doc: isa
version: 4
status: current; supersedes the instruction-set sections of "PIO-Style Protocol Engine ISA and Microarchitecture.pdf" and isa.md v2/v3
---
# PIO-inspired protocol engine: instruction set and instruction memory (v4)

Each instruction is a fixed 32-bit word: a 16-bit core in [15:0] that borrows the RP2350 PIO encoding (IRQ, OUT EXEC and MOV EXEC removed, opcode 110 reused as EXT) and a 16-bit extension half, XT, in [31:16]. The RP2350 PIO is the starting point and the inspiration, not a conformance target: this document defines the behavior, and where we chose to differ from the RP2350 the differences are listed at the end. Instructions live in one IHP SRAM macro, RM_IHPSG13_1P_512x32, with a synchronous read that is hidden by fetching the next PC one edge early, so every instruction still takes 1 + delay cycles and jumps cost nothing.

## Decisions and rationale

| Decision | Why | Cost or alternative |
| --- | --- | --- |
| Fixed 32-bit words, borrowed 16-bit core kept in [15:0] | Matches the 32-bit SRAM width at no extra cost, and gives 16 extension bits instead of 8. Keeping the borrowed core in the low half lets our assembler reuse pioasm syntax and lets pico-examples programs port with small, listed edits | Host writes two 16-bit words per instruction |
| No EXEC: OUT EXEC, MOV EXEC and host INSTR removed | The SRAM word goes straight into decode, with no latch or mux on the critical path, and the latch's stall, fault and host-word special cases disappear. Every job of host INSTR is covered by RESTART (ENTRY_PC, park levels, cleared registers) or by a start-up block at ENTRY_PC | Instruction streams from the FIFO are lost; the I2C port dispatches fixed START/STOP routines with `out pc` instead |
| IMEM = one 512 x 32 single-port SRAM | Holds every baseline and stretch program resident (about 16 programs of 32 words). Slow-corner clock-to-Q is 6.4 ns, leaving about 10 ns of the 16.7 ns cycle for decode and next-PC. Footprint 417 x 191 um, about 0.08 mm2 or 8% of the 8x4 area. Frees the roughly 3,100 flops and 128:1 mux of the flop memory for other uses | Brings back the old plan's top risk: SRAM integration (manual placement, ExtendPowerStripes, LVS, IR drop). Only the 1024x8 macro is silicon-proven on Tiny Tapeout |
| Not 1024 x 32 | Twice the programs we can name, 7.3 ns clock-to-Q (0.9 ns worse) and 0.14 mm2 | Kept as a growth option if timing has margin |
| Not 256 x 32 | Fastest (5.1 ns) and smallest, but fills up once stretch protocols arrive | First fallback if 60 MHz does not close: same footprint class, one address bit less |
| Next-PC fetch, no pipeline | The SM drives the SRAM address with next_pc, so the macro's address register acts as the PC. The word for cycle n+1 is read on the edge that ends cycle n. No bubbles on jumps, wrap, stalls or delays, and the timing contract is unchanged | Critical path becomes SRAM clock-to-Q, decode, stall and condition check, next-PC mux, SRAM address setup (and the pin path from the same Q). Estimated 12 to 13 ns at the slow corner; must be confirmed post-route |
| Host writes IMEM only while the SM is stopped | Single port: a host write while running would steal a fetch cycle and break cycle-exact timing | Lose "reload a free slot while running"; with 512 words everything stays resident, so this is rarely needed. A dual-port 512x32 (685 x 220 um) would restore it |
| IMEM readable by the host | The SRAM read port is free while stopped, so the loader can read back and verify every word | None |
| SRAM-only fallbacks behind one wrapper | `pio_imem` uses SRAM macros only, in silicon and in simulation. If 60 MHz does not close, the first fallback is the 256 x 32 macro; if the 512 x 32 macro will not integrate, four proven 1024x8 macros side by side (7.0 ns clock-to-Q). Either keeps the synchronous read, so the SM and the timing contract do not change | No flop memory to fall back on: a macro problem has to be solved with another macro. Each fallback is a wrapper change plus its own integration work |

Rejected again: a fully custom or re-encoded 16-bit core (no timing gain, and it would lose pioasm syntax and pico-examples as a starting point), and a fetch pipeline with branch prediction (adds bubbles and verification work that the next-PC fetch avoids).

## Word format

```text
 31        24 23    20 19    16 15   13 12      8 7          0
+------------+--------+--------+-------+---------+------------+
|    OPX     |   PG   | DLYHI  |  op   | dly/ss  |    args    |   XT = [31:16], PIO core = [15:0]
+------------+--------+--------+-------+---------+------------+
```

| XT field | Applies to | Meaning; 0 = PIO behavior |
| --- | --- | --- |
| DLYHI [19:16] | Every opcode | High bits of the delay: delay = {DLYHI, low delay bits}, packed with no gap, so with d delay bits left after side-set the range is 0 to 2^(d+4) - 1: 511 cycles without side-set, 127 with 2 side-set bits |
| PG [23:20] | JMP only (must be 0 elsewhere) | Page offset: target = {PC[8:5] + PG (mod 16), addr[4:0]}. PG = 0 stays in the current 32-word page, as PIO jumps do |
| OPX [31:24] | SET: literal high bits. JMP and WAIT: reserved, must be 0. Others: must be 0 | SET literal = {OPX, data[4:0]}, 0 to 8,191; SET PINS/PINDIRS use the low SET_COUNT bits (0 to 8) |

Room left on purpose: OPX on JMP and WAIT is reserved for the extensions still under discussion (compare against an immediate, WAIT with a timeout, a CRC-is-zero condition). None of them is committed; a word that sets these bits faults today, so adding them later cannot change an existing program.

## Program counter and instruction memory

- PC is 9 bits and addresses all 512 words. 32-word pages remain as a loader convention, a JMP range and the unit of the LOADED and PAGES bits (16 pages).
- Next PC: jump target if taken; else WRAP_BOTTOM if PC = WRAP_TOP; else PC + 1 mod 512. ENTRY_PC, WRAP_TOP and WRAP_BOTTOM are 9-bit profile fields.
- OUT PC and MOV PC set PC = {PC[8:5], value[4:0]}, staying in the current page. They are also how a program dispatches on data (a jump table in the page).
- There is no EXEC: OUT dst 111 and MOV dst 100 are reserved, and the host has no INSTR register. The SRAM is the only instruction source.
- Each profile has PAGES[15:0], the pages its program uses. CTRL.ENABLE is refused unless PAGES is not 0, ENTRY_PC's page is in PAGES, and every page in PAGES is LOADED.
- Page guard: an instruction issued from a page outside the active profile's PAGES faults the SM like a reserved word (fault cause FAULT_PAGE), so a program cannot run on into unloaded memory by falling through, wrapping or jumping. The check uses PC and PAGES, both flops, so it is off the SRAM-to-decode path.
- A program written in pioasm syntax runs in any page: the loader relocates JMP addresses within the page, as the Pico SDK does, and sets ENTRY_PC, IDLE_PC and the wrap fields to absolute addresses.

### Fetch timing (synchronous SRAM)

```text
edge E(n):    SRAM registers address = next_pc computed during cycle n-1
cycle n:      SRAM Q valid after clock-to-Q; decode, stall check, execute; compute next_pc
edge E(n+1):  commit (registers, FIFOs, pin pads); SRAM registers next_pc
```

- When the SM does not advance (sm_en low, delay counting, stall, STOPPED), next_pc = PC, so the same word is read again.
- RESTART presents ENTRY_PC on the edge that applies it, so the first instruction runs on the following cycle, as before.
- The SRAM word goes straight into decode; nothing is selected or latched in between.

### Host access and load time

- IMEM_DATA reads and writes use two 16-bit transfers per word, [31:16] first, under one SPI chip-select assertion. Each frame can carry multiple complete words. The lower half commits a write or advances the read address. If the frame ends after the upper half, the next frame retries the word at the same address and HOST_ERR records an incomplete pair if clear. The SM owns the port while RUNNING or CTRL.ENABLE is set. An accepted read half still ends an in-progress page load when it commits. See the [host register map](rtl-modules/register_map.md#32-bit-data-transfers).
- A page is LOADED once words 0 to 31 are written in order. Writing word 0 clears the page's LOADED bit until that load completes, so a reload that stops part way leaves the page marked not loaded.
- A full 512-word load is about 1,024 host words; at a 5 MHz link (3.2 us per 16-bit word) that is about 3.3 ms, once after reset. The four baseline programs (under 100 words) load in under 1 ms.

Toolchain: `programs/pioasm_x.py`, our own assembler, accepts pioasm syntax plus XT forms (`jmp far label`, long delays, `set x, 5000`) and EXT mnemonics, and emits 32-bit words. Its regression test: for every program without XT or EXT, its low 16 bits equal pioasm's output. That checks our encoder against an independent one; it is not a claim that programs behave as on the RP2350.

## Encoding

The core is 16 bits: opcode [15:13], delay/side-set [12:8], arguments [7:0]. The delay/side-set field works the same for every opcode, EXT included. The Origin column says where each instruction was borrowed from; the behavior is the one defined here.

| Op | Mnemonic | [7:0] | Effect | Origin |
| --- | --- | --- | --- | --- |
| 000 | JMP cond, addr | [7:5] cond, [4:0] addr | Jump to addr in the page PG pages ahead if cond holds | RP2040 + XT |
| 001 | WAIT pol, src, idx | [7] pol, [6:5] src, [4:0] idx | Stall until the selected pin equals pol | RP2350 |
| 010 | IN src, n | [7:5] src, [4:0] n (0 = 32) | Shift n bits from src into ISR | RP2040 |
| 011 | OUT dst, n | [7:5] dst (111 reserved), [4:0] n (0 = 32) | Shift n bits from OSR to dst | RP2040, no EXEC |
| 100 | PUSH iffull, block | [7]=0, [6] iffull, [5] block, [4:0]=0 | ISR to RX FIFO, clear ISR | RP2040 |
| 100 | PULL ifempty, block | [7]=1, [6] ifempty, [5] block, [4:0]=0 | TX FIFO to OSR | RP2040 |
| 101 | MOV dst, op, src | [7:5] dst (100 reserved), [4:3] op, [2:0] src | Copy 32 bits, optionally inverted or bit-reversed | RP2350 (PINDIRS dst), no EXEC |
| 110 | EXT sub, args | [7:5] sub-op, [4:0] args | CRC unit or injector trigger, below | Ours |
| 111 | SET dst, data | [7:5] dst, [4:0] data | Write the literal {OPX, data} | RP2040 + XT |

WAIT sources:

| WAIT src | Meaning |
| --- | --- |
| 00 GPIO | Absolute pin idx (0 to 7) |
| 01 PIN | idx 0 to 7, relative to IN_BASE, modulo 8; idx 8 to 31 reserved |
| 10 | Reserved (was IRQ) |
| 11 JMPPIN | Pin JMP_PIN + idx[1:0], modulo 8; idx[4:2] must be 0 |

## EXT (opcode 110)

The CRC unit holds two 32-bit registers, CRC and POLY. RESTART clears both. X and Y stay free for loop counters.

| [7:5] | Mnemonic | [4:0] | Effect |
| --- | --- | --- | --- |
| 000 | CRC bsrc, dir | [4:3] bsrc, [2] dir, [1:0]=00 | Feed one bit b into CRC |
| 001 | CRCLD | 00000 | CRC <- X, POLY <- Y |
| 010 | CRCRD | 00000 | X <- CRC |
| 011 | FITRIG | 00000 | One trigger event to the fault injector, if FI_CFG selects it |
| 100 to 111 | reserved | | Fault |

CRC bit source `bsrc`: 00 OSR_LSB and 01 OSR_MSB are the bit the next OUT will shift out (OSR_LSB when OUT shifts right, OSR_MSB when it shifts left); 10 IN_LAST is the last bit an IN shifted in; 11 is reserved. Use an OSR source with CRC before OUT, and IN_LAST with CRC after IN. Both work across word boundaries:

- OSR sources look through autopull. When autopull is on and the OSR is exhausted, the next OUT will refill from TX before it shifts, so CRC reads the bit from the TX head instead of the stale OSR, and stalls while TX is empty, exactly as that OUT would.
- IN_LAST is a 1-bit register. Every IN loads it with the bit at the ISR's shift-in end after the shift (ISR[31] when IN shifts right, ISR[0] when it shifts left), before an autopush clears the ISR. RESTART clears it.

```text
dir = 0, reflected (LSB first):  fb = CRC[0]  ^ b;  CRC = (CRC >> 1) ^ (fb ? POLY : 0)
dir = 1, normal (MSB first):     fb = CRC[31] ^ b;  CRC = (CRC << 1) ^ (fb ? POLY : 0)
```

- Reflected CRCs (USB, 1-Wire, Ethernet) use the reflected polynomial, right-aligned. Normal CRCs (CAN, SD) use the polynomial left-aligned, and the result sits in the top bits of CRC.
- Bits of CRC outside the CRC's width must start at 0: a reflected CRC narrower than 32 bits shifts its upper bits down into the result, and a normal one shifts its lower bits up. Load a W-bit initial value with exactly W bits set. For CRC-16/USB (initial 0xFFFF): `mov osr, ~null` then `out x, 16` gives X = 0x0000FFFF with either OUT direction; `mov x, ~null` would give 0xFFFFFFFF and a wrong CRC.
- CRCLD loads CRC and POLY together, so Y must hold the polynomial whenever CRC is re-initialized. A 32-bit polynomial does not fit SET's 13-bit literal: take it from the TX FIFO (`pull`, `mov y, osr`) or build it with IN.
- Parity is a reflected CRC with POLY = 1 and CRC = 0: after n bits, CRC[0] is the XOR of the bits.
- Stalls: only CRC from an OSR source, when autopull will refill and TX is empty (above). Otherwise every EXT sub-op completes in one cycle and takes its delay normally.
- FITRIG: the injector counts FITRIG events instead of pin edges when FI_CFG.TRIG_SRC = 1. COUNT, DELAY and WIDTH keep their meaning. The injector registers each FITRIG before counting it (so FITRIG adds nothing to the SRAM-to-pad path), and the disturbance reaches the pads DELAY + 1 system cycles after the FITRIG's commit edge, the edge where its own side-set and pin writes land. See `docs/rtl-modules/fault_injector.md`.

### Assembler syntax

`programs/pioasm_x.py` accepts these mnemonics with the usual `side` and `[delay]`:

```text
crc osr_lsb, refl [2]     ; bsrc names: osr_lsb, osr_msb, in_last; dir: refl or norm
crcld
crcrd side 1
fitrig
```

Example, UART TX with even parity (8E1), LSB first, OUT shifting right, 8 SM cycles per bit (CLKDIV = f_clk / (8 x baud)). OUT and SET pins are both the TX pin, counts 1; park TX high; IDLE_PC is the `pull`. Every bit lasts exactly 8 SM cycles: the setup instructions run while a bit is held, and their delays are shortened to make room.

```text
.wrap_target
    pull                  ; idle point (IDLE_PC): line held high by the stop bit
    set x, 0
    set y, 1
    crcld                 ; CRC = 0, POLY = 1
    set pins, 0 [5]       ; start bit: 6 + set x + crc = 8 cycles
    set x, 7              ; 8 data bits
bitloop:
    crc osr_lsb, refl     ; fold in the bit about to go out
    out pins, 1 [5]       ; data bit: 6 + jmp + (crc or crcrd) = 8 cycles
    jmp x-- bitloop
    crcrd                 ; X[0] = even-parity bit
    mov pins, x [7]       ; parity bit: 8 cycles
    set pins, 1 [7]       ; stop bit: 8 cycles, plus the next frame's setup
.wrap
```

## Reserved encodings (fault the SM)

Non-zero PG on any opcode but JMP; non-zero OPX on any opcode but SET (reserved on JMP and WAIT for future extensions); opcode 110 with sub-op 100 to 111, non-zero must-be-zero args, or CRC bit source 11; WAIT src 10; WAIT JMPPIN with idx[4:2] non-zero; WAIT GPIO or WAIT PIN with idx 8 to 31; IN src 100, 101; OUT dst 111 (was EXEC); MOV dst 100 (was EXEC); MOV op 11; MOV src 100; SET dst other than 000, 001, 010, 100; PUSH/PULL with [4:0] non-zero (this includes the RP2350 RX-FIFO random-access forms).

Issuing any word from a page outside the active profile's PAGES faults the same way (page guard, above).

## Verification consequences

- The software model, written from this document, is the reference. RTL and model must agree every cycle on PC, registers, FIFOs and pins, for directed tests and for random legal programs with XT and EXT words included; random reserved words must always fault.
- EXT: the model implements the CRC equations above. Check CRC against known vectors for CRC-5/USB, CRC-16/USB, CRC-15/CAN, CRC-8/MAXIM and CRC-32, parity against all 256 bytes, and both CRC recipes across autopull and autopush boundaries.
- Protocol checkers judge the ported programs as a device would see them, which is what matters; their timing is defined by our program text and CLKDIV, not by the RP2350.
- RP2350 traces are an optional cross-check for programs whose behavior happens to coincide (no XT, no EXT, no autopull refill timing, no pin ranges that wrap past pin 7). A mismatch there is a reason to look, not a requirement to match.

## Differences from RP2350 PIO

Informative, for the write-up. Each is a choice, not a defect.

| Area | RP2350 PIO | Here |
| --- | --- | --- |
| Word | 16 bits | 32 bits: XT half adds long delays, page jumps, 13-bit SET literal |
| IRQ | IRQ instruction and WAIT IRQ | Removed; opcode 110 is EXT (CRC, FITRIG), WAIT src 10 reserved |
| EXEC | OUT EXEC, MOV EXEC, SMx_INSTR | Removed; OUT dst 111 and MOV dst 100 reserved; no host INSTR |
| Reserved encodings | Undefined or ignored | Fault the SM, PC on the bad word, no side-set |
| Program memory | 32 words, 5-bit PC | 512 words, 9-bit PC, 32-word pages; issuing outside PAGES faults |
| Autopull | Refills in the background, may stall an OUT one cycle | Refills only inside an OUT (or looked through by CRC); no background refill |
| Pins | 32 or 48 GPIOs, ranges modulo 32, IN_COUNT mask | 8 pins, ranges modulo 8, IN reads 8 pins (bits 31:8 are 0); WAIT GPIO/PIN index 0 to 7 |
| RESTART | Separate SM restart, clock divider restart, FIFO clear | One RESTART: clears registers and divider, flushes both FIFOs, loads ENTRY_PC and park levels |
| IDLE | None | STATUS.IDLE = stalled at the profile's IDLE_PC |
| Fault handling | None | FAULTED state with a cause; a fault clears CTRL.ENABLE |
