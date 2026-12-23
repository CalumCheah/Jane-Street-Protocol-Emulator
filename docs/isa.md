---
doc: isa
version: 4
status: current; supersedes the instruction-set sections of "PIO-Style Protocol Engine ISA and Microarchitecture.pdf" and isa.md v2/v3
---
# PIO-compatible protocol engine: instruction set and instruction memory (v4)

Each instruction is a fixed 32-bit word: the 16-bit PIO core in [15:0] (RP2350 PIO encoding, IRQ removed, opcode 110 reused as EXT) and a 16-bit extension half, XT, in [31:16]. When XT is 0 the word means exactly what pioasm meant. Instructions live in one IHP SRAM macro, RM_IHPSG13_1P_512x32, with a synchronous read that is hidden by fetching the next PC one edge early, so every instruction still takes 1 + delay cycles and jumps cost nothing.

## Decisions and rationale

| Decision | Why | Cost or alternative |
| --- | --- | --- |
| Fixed 32-bit words, PIO core kept in [15:0] | Matches the 32-bit SRAM width at no extra cost, and gives 16 extension bits instead of 8. Keeping the PIO core in the low half keeps pioasm, pico-examples and the RP2350 reference valid for every word with XT = 0 | Host writes two 16-bit words per instruction |
| IMEM = one 512 x 32 single-port SRAM | Holds every baseline and stretch program resident (about 16 programs of 32 words). Slow-corner clock-to-Q is 6.4 ns, leaving about 10 ns of the 16.7 ns cycle for decode and next-PC. Footprint 417 x 191 um, about 0.08 mm2 or 8% of the 8x4 area. Frees the roughly 3,100 flops and 128:1 mux of the flop memory for other uses | Brings back the old plan's top risk: SRAM integration (manual placement, ExtendPowerStripes, LVS, IR drop). Only the 1024x8 macro is silicon-proven on Tiny Tapeout |
| Not 1024 x 32 | Twice the programs we can name, 7.3 ns clock-to-Q (0.9 ns worse) and 0.14 mm2 | Kept as a growth option if timing has margin |
| Not 256 x 32 | Fastest (5.1 ns) and smallest, but fills up once stretch protocols arrive | First fallback if 60 MHz does not close: same footprint class, one address bit less |
| Next-PC fetch, no pipeline | The SM drives the SRAM address with next_pc, so the macro's address register acts as the PC. The word for cycle n+1 is read on the edge that ends cycle n. No bubbles on jumps, wrap, stalls or delays, and the timing contract is unchanged | Critical path becomes SRAM clock-to-Q, decode, stall and condition check, next-PC mux, SRAM address setup (and the pin path from the same Q). Estimated 12 to 13 ns at the slow corner; must be confirmed post-route |
| Host writes IMEM only while the SM is stopped | Single port: a host write while running would steal a fetch cycle and break cycle-exact timing | Lose "reload a free slot while running"; with 512 words everything stays resident, so this is rarely needed. A dual-port 512x32 (685 x 220 um) would restore it |
| IMEM readable by the host | The SRAM read port is free while stopped, so the loader can read back and verify every word | None |
| SRAM-only fallbacks behind one wrapper | `pio_imem` uses SRAM macros only, in silicon and in simulation. If 60 MHz does not close, the first fallback is the 256 x 32 macro; if the 512 x 32 macro will not integrate, four proven 1024x8 macros side by side (7.0 ns clock-to-Q). Either keeps the synchronous read, so the SM and the timing contract do not change | No flop memory to fall back on: a macro problem has to be solved with another macro. Each fallback is a wrapper change plus its own integration work |

Rejected again: fully custom or re-encoded ISA (no timing gain, loses every reference), and a fetch pipeline with branch prediction (adds bubbles and verification work that the next-PC fetch avoids).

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
- OUT PC and MOV PC set PC = {PC[8:5], value[4:0]}, staying in the current page.
- OUT EXEC and MOV EXEC execute source[15:0] with XT = 0, as PIO does, so a JMP among them stays in the current page and pico-examples i2c works in any page. Host INSTR takes a full 32-bit word.
- Each profile has PAGES[15:0], the pages its program uses. CTRL.ENABLE is refused unless all of them are LOADED.
- A pioasm program runs unchanged in any page: the loader relocates JMP addresses within the page, as the Pico SDK does, and sets ENTRY_PC and the wrap fields to absolute addresses.

### Fetch timing (synchronous SRAM)

```text
edge E(n):    SRAM registers address = next_pc computed during cycle n-1
cycle n:      SRAM Q valid after clock-to-Q; decode, stall check, execute; compute next_pc
edge E(n+1):  commit (registers, FIFOs, pin pads); SRAM registers next_pc
```

- When the SM does not advance (sm_en low, delay counting, stall, STOPPED), next_pc = PC, so the same word is read again.
- RESTART presents ENTRY_PC on the edge that applies it, so the first instruction runs on the following cycle, as before.
- A pending EXEC word is selected after the SRAM output, so it adds a mux to the path but no cycle.

### Host access and load time

- IMEM_DATA takes two 16-bit writes per word ([31:16] first, committed on the second) and can be read the same way. Both are refused while RUNNING.
- A full 512-word load is about 1,024 host words; at a 5 MHz link (3.2 us per 16-bit word) that is about 3.3 ms, once after reset. The four baseline programs (under 100 words) load in under 1 ms.

Toolchain: `programs/pioasm_x.py`, our own assembler, accepts pioasm syntax plus XT forms (`jmp far label`, long delays, `set x, 5000`) and EXT mnemonics, and emits 32-bit words. Its acceptance test: for every program without XT or EXT, its low 16 bits equal pioasm's output bit for bit.

## Encoding

The PIO core is 16 bits: opcode [15:13], delay/side-set [12:8], arguments [7:0]. The delay/side-set field works the same for every opcode, EXT included.

| Op | Mnemonic | [7:0] | Effect | Source |
| --- | --- | --- | --- | --- |
| 000 | JMP cond, addr | [7:5] cond, [4:0] addr | Jump to addr in the page PG pages ahead if cond holds | RP2040 + XT |
| 001 | WAIT pol, src, idx | [7] pol, [6:5] src, [4:0] idx | Stall until the selected pin equals pol | RP2350 |
| 010 | IN src, n | [7:5] src, [4:0] n (0 = 32) | Shift n bits from src into ISR | RP2040 |
| 011 | OUT dst, n | [7:5] dst, [4:0] n (0 = 32) | Shift n bits from OSR to dst | RP2040 |
| 100 | PUSH iffull, block | [7]=0, [6] iffull, [5] block, [4:0]=0 | ISR to RX FIFO, clear ISR | RP2040 |
| 100 | PULL ifempty, block | [7]=1, [6] ifempty, [5] block, [4:0]=0 | TX FIFO to OSR | RP2040 |
| 101 | MOV dst, op, src | [7:5] dst, [4:3] op, [2:0] src | Copy 32 bits, optionally inverted or bit-reversed | RP2350 (PINDIRS dst) |
| 110 | EXT sub, args | [7:5] sub-op, [4:0] args | CRC unit or injector trigger, below | Ours |
| 111 | SET dst, data | [7:5] dst, [4:0] data | Write the literal {OPX, data} | RP2040 + XT |

Operand fields are unchanged from v1 except WAIT src:

| WAIT src | Meaning |
| --- | --- |
| 00 GPIO | Absolute pin idx (0 to 7) |
| 01 PIN | idx relative to IN_BASE, modulo 8 |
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

CRC bit source `bsrc`: 00 OSR[0], 01 OSR[31], 10 ISR[31], 11 ISR[0]. Pick the bit about to be shifted out (CRC before OUT) or just shifted in (CRC after IN).

```text
dir = 0, reflected (LSB first):  fb = CRC[0]  ^ b;  CRC = (CRC >> 1) ^ (fb ? POLY : 0)
dir = 1, normal (MSB first):     fb = CRC[31] ^ b;  CRC = (CRC << 1) ^ (fb ? POLY : 0)
```

- Reflected CRCs (USB, 1-Wire, Ethernet) use the reflected polynomial, right-aligned. Normal CRCs (CAN, SD) use the polynomial left-aligned, and the result sits in the top bits of CRC.
- Parity is a reflected CRC with POLY = 1 and CRC = 0: after n bits, CRC[0] is the XOR of the bits.
- Stalls: none. Every EXT sub-op completes in one cycle and takes its delay normally.
- FITRIG: the injector counts FITRIG events instead of pin edges when FI_CFG.TRIG_SRC = 1. COUNT, DELAY and WIDTH keep their meaning; the latency from the FITRIG commit edge to the disturbance is fixed and is measured in the model before it is documented.

### Assembler syntax

`programs/pioasm_x.py` accepts these mnemonics with the usual `side` and `[delay]`:

```text
crc osr_lsb, refl [2]     ; bsrc names: osr_lsb, osr_msb, isr_msb, isr_lsb; dir: refl or norm
crcld
crcrd side 1
fitrig
```

Example, UART TX with even parity (8E1), LSB first, OUT shifting right:

```text
    set x, 0
    set y, 1
    crcld                 ; CRC = 0, POLY = 1
    pull                  ; byte to send
    set pins, 0 [7]       ; start bit
    set x, 7              ; 8 data bits
bitloop:
    crc osr_lsb, refl     ; parity of the bit about to go out
    out pins, 1 [5]
    jmp x-- bitloop
    crcrd                 ; X[0] = parity bit
    mov osr, x
    out pins, 1 [6]
```

## Reserved encodings (fault the SM)

Non-zero PG on any opcode but JMP; non-zero OPX on any opcode but SET (reserved on JMP and WAIT for future extensions); opcode 110 with sub-op 100 to 111, or non-zero must-be-zero args; WAIT src 10; WAIT JMPPIN with idx[4:2] non-zero; WAIT GPIO idx 8 to 31; IN src 100, 101; MOV op 11; MOV src 100; SET dst other than 000, 001, 010, 100; PUSH/PULL with [4:0] non-zero (this includes the RP2350 RX-FIFO random-access forms).

## Verification consequences

- Non-EXT programs: differential against the RP2350 PIO and the software emulator, as before. Programs that use WAIT JMPPIN or MOV PINDIRS still run on the RP2350.
- EXT: the model implements the CRC equations above. Check CRC against known vectors for CRC-5/USB, CRC-16/USB, CRC-15/CAN, CRC-8/MAXIM and CRC-32, and parity against all 256 bytes.
- XT: programs with XT = 0 run on the RP2350 unchanged. A program that uses XT is checked against the model; where an XT program has a pure-PIO equivalent (for example a long delay split into several instructions), compare pin traces of the two.
- Random-program tests generate XT and EXT words for the model comparison only, and exclude them from RP2350 runs.
