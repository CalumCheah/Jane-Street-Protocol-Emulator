# PIO-style protocol engine: build instructions and rationale

Dec 18, 2026

Build one PIO-inspired state machine (SM) running ISA v4: fixed 32-bit words that add a 16-bit extension half (long delays, cross-page jumps, 13-bit literals) to a 16-bit core borrowed from the RP2350 PIO encoding, with IRQ, OUT EXEC and MOV EXEC removed and the IRQ opcode reused for CRC/parity and a fault-injector trigger. It runs at 60 MHz from a 512 x 32 IHP SRAM macro, read with the next PC so the synchronous read costs no cycle. Ship it with our assembler (pioasm syntax plus our extensions) as the toolchain and our software model, written from docs/isa.md, as the behavioral reference. The RP2350 PIO is the inspiration and starting point, not a conformance target: we change its behavior wherever that makes the design simpler, safer or easier to verify. These instructions turn the design, with the instruction set and instruction memory defined in docs/isa.md (v4), into an ordered build, and give the reason behind every design decision. Submission is due January 18, 2027, 11:59 p.m. AoE.

## Competition constraints

Every decision below traces back to one of these rules from the [competition page](https://blog.janestreet.com/protocol-emulator-asic-competition/) (read Dec 18, 2026).

| Constraint | Rule | What it forces in this design |
| --- | --- | --- |
| Deadline | Jan 18, 2027, 11:59 p.m. AoE; about 4 designs taped out on the March 2027 CMOS5L shuttle | One month of work: reuse an existing ISA and toolchain instead of inventing them |
| Process | IHP 130 nm CMOS5L through Tiny Tapeout, 1.2 V core | One-cycle fetch to pad must close at 16.7 ns; measure it in week one |
| Area | 8x4 tiles, about 1.0 mm², budget about 1K cells per tile; designs that use the area are favored | A 512 x 32 SRAM macro and a 32-bit datapath are affordable; spare area goes to a growth list |
| Timing sign-off | Check timing after full place and route, not synthesis alone; leave room for clock tree | Timing gates are on post-route numbers only |
| Pins | 8 in, 8 out, 8 bidirectional, plus clock and reset; no analog pads | PIO GPIO space is the 8 uio pins; host link uses ui\_in\[2:0\] and uo\_out\[0\] |
| Pad speed | About 10 ns round trip, about 66 MHz max output (estimates) | Fast SPI receive is pad-limited, not SM-limited; add sync bypass for SM-clocked inputs |
| Clock | No required frequency; 60 MHz confirmed on the demo board | 60 MHz baseline, 48 MHz fallback, fractional divider for exact baud rates |
| SRAM | IHP macros allowed, but power-stripe, LVS and IR-drop checks are needed | One 512 x 32 macro holds the instructions; budget time for placement, power stripes, LVS and IR drop; fallbacks are other IHP macros, never flops |
| Reset and deselection | Flops do not start at 0; deselection powers down and loses state | Reset every register explicitly; host reloads programs after reselection |
| Program loading | Loading is part of the design; demo board’s RP2350 is the natural host | Host SPI link plus a host driver that loads all programs once |
| Submission | Public repo with RTL, tests, passing GDS and precheck, architecture and ISA docs, assembler or toolchain, example programs, verification write-up, AI-use statement | Each item is a build step below, not an afterthought |
| Sign-off | Clean Tiny Tapeout flow and precheck; gate-level simulation strongly recommended | Gate-level runs of every program are in the verification plan |
| Judging | No fixed weights. Flexibility first, then protocols shown, unique capabilities, design and verification; write-up weighed heavily | A familiar, assembler-supported ISA with long delays, 512-word programs and on-chip CRC shows flexibility; fault injector is the unique feature; RTL-versus-model testing plus protocol checkers is the verification story |
| Protocols | Start with UART, SPI, I2C; stretch: low-speed USB, 10 Mbit Ethernet; others: JTAG, SWD, PS/2, CAN | Baseline UART, SPI, I2C; free pages and cross-page jumps for stretch protocols |
| Pluses | Concurrent protocols; controller and target roles; more on-chip work for USB and Ethernet | Concurrency is a plus, not a rule, so one SM is acceptable; a second SM is the last growth item |
| External parts | Pull-ups, transceivers and level shifters go on a Pmod and must be documented | Document I2C pull-ups and any level shifting in the write-up |

## Architecture overview

One PIO state machine sits between the host SPI link and the pin fabric and runs one protocol at a time. All four programs stay resident in the SRAM instruction memory, and the host switches protocol by selecting one of four stored profiles in a single CTRL write.

```text
RP2350 host  --SPI ui_in[2:0], uo_out[0]-->  host_spi + register_map
                                             (profile banks 0-3, SM bank 4, global bank 7;
                                              refusal rules, HOST_ERR, IRQ)
                                                     |  load, configure, FIFO data
                                                     v
+----------------------------- PIO block (one SM, one protocol at a time) ---------------+
|  IMEM                        State machine                 Profiles 0-3                 |
|  SRAM 512 x 32 -----------> PC, X, Y, ISR, OSR (32-bit) <-- ENTRY_PC, CLKDIV, EXECCTRL |
|  sync read at next PC        16.8 fractional divider        SHIFTCTRL, PINCTRL          |
|  all 4 protocols resident    TX and RX FIFOs, 4 x 32        one active per run          |
|                                   |            ^                                        |
|                                   v            |                                        |
|                              Pin latches       |                                        |
|                              OUT[7:0], DIR[7:0], PIN_EN; park levels load on restart   |
+-----------------------------------|------------|---------------------------------------+
                                    v            | pin inputs
gpio_fabric: pin enable -> open-drain map ->     |
  fault injector -> park/state gating -> pad reg |
                                    |            |
                                    v            |
                         uio[7:0] protocol pins --> 2-flop sync (per-pin bypass)
```

The host loads programs once after reset. The state machine reads the SRAM with the next PC on the edge before each cycle, so every instruction takes 1 + delay cycles. Every output passes through the fabric’s safety gating before one pad register; inputs return through a two-flop synchronizer, which SM-clocked inputs such as SPI MISO can bypass.

Estimated size is 5 to 8K cells of the nominal 32K plus one 512 x 32 SRAM macro (417 x 191 um, about 8% of the area). Flops: about 620 in the SM including CRC (half in FIFOs), 470 in profiles and 180 in pins and fabric. Synthesis replaces these numbers in step 10.

## Design decisions and rationale

The overriding reason is schedule: with one month left, spend it on RTL and verification, not on building a new ISA, its tools and multi-engine coordination. Each row names the constraint it answers, so the write-up can reuse this table directly.

### Instruction set

| Decision | Constraint it answers | Why | Cost, or alternative rejected |
| --- | --- | --- | --- |
| RP2350 PIO 16-bit encoding (pioasm `.pio_version 1`) borrowed as the 16-bit core of a 32-bit word, plus a 16-bit extension half (XT) | Flexibility judged first; one month; toolchain required | pioasm syntax becomes our assembler's syntax and pico-examples become the first programs, ported with small listed edits. RP2350 over RP2040 because it is the chip on the board and adds WAIT JMPPIN and MOV PINDIRS. XT lifts PIO's three real limits for us (32-word programs, delay shared with side-set, 5-bit literals). The behavior is ours, defined in docs/isa.md; the RP2350 is not a reference we must match | A fully custom or re-encoded 16-bit ISA was evaluated and rejected: new syntax and programs from scratch, no timing gain. XT costs two host transfers per word and our own assembler, whose encoder is checked against pioasm |
| IRQ removed | One SM, area and verification effort | With one SM there is nothing to signal; IRQ uses in pico-examples become PUSHes of flagged words | Some example programs need small edits, each listed in the write-up |
| OUT EXEC, MOV EXEC and host INSTR removed | Timing at 60 MHz; verification effort | The SRAM word goes straight into decode, with no latch or mux on the critical path, and the latch's stall, fault and host-word cases disappear. RESTART (ENTRY_PC, park levels, cleared registers) and a start-up block at ENTRY_PC cover every job of host INSTR | I2C dispatches fixed START/STOP routines with `out pc` instead of executing instructions from the FIFO; no host poke of SM registers |
| Opcode 110 reused as EXT: one-bit CRC/parity step (CRC, CRCLD, CRCRD) and FITRIG | Protocol breadth; unique capabilities; on-chip CRC is a listed plus | PIO has no XOR, so parity and CRC otherwise take a loop per bit or the host. One instruction per bit covers UART, PS/2 and SWD parity and USB, CAN, SD, 1-Wire and Ethernet CRCs. FITRIG fires the injector at an exact protocol point. It is the only free opcode | About 64 flops and 100 gates; EXT needs our assembler and is verified against the model and known CRC vectors |
| Reserved encodings fault the SM, and so does issuing from a page outside PAGES | Verification approach; safety | A bad load, a corrupted word or a program running into unloaded memory becomes a visible FAULTED state with a cause, so illegal-program tests have a defined result. A fault clears CTRL.ENABLE, so clearing it never resumes the SM by itself | Programs must declare every page they use in PAGES |
| 32-bit X, Y, ISR, OSR and FIFOs | Protocol breadth; easy porting | Keeps PIO’s “0 means 32” counts exact; 24- and 32-bit SPI words and long JTAG scans need no extra code | About twice the register area of 16 bits, which the area budget allows |

### Execution and timing

| Decision | Constraint it answers | Why | Cost, or alternative rejected |
| --- | --- | --- | --- |
| One instruction per cycle, no pipeline | Verification; PIO timing model | Cycle count equals program text; no hazards, flushes or branch penalties to verify | SRAM Q to next-PC and to pad must close in one 16.7 ns cycle |
| 60 MHz baseline, 48 MHz fallback | No required clock; 60 MHz confirmed on the board; about 66 MHz pad limit | 60 MHz gives 60 instructions per microsecond and sits under the pad limit | If timing fails, drop to 48 MHz and recompute dividers only |
| 16.8 fractional clock divider | Standard UART and I2C rates | Exact or near-exact UART and I2C rates at 60 and 48 MHz, with the same formula as the Pico SDK | One system cycle (16.7 ns) of jitter when FRAC is not 0 |
| Per-pin input sync bypass | Pad round trip about 10 ns | SPI receive at our own SCK gains one cycle of input latency | Only safe for SM-clocked inputs; default stays two-flop sync |
| Register after the fabric, held in reserve | Post-route timing | If the PC-to-pad path misses, all outputs move one cycle later together, keeping relative timing | Fast SPI reply window shrinks by one cycle |

### Memory and programs

| Decision | Constraint it answers | Why | Cost, or alternative rejected |
| --- | --- | --- | --- |
| 512 x 32 single-port IHP SRAM, read with the next PC | Area is favored; protocol breadth; 60 MHz | All baseline and stretch programs stay resident. Driving the SRAM address with the next PC hides the synchronous read, so jumps and wrap still cost nothing; 6.4 ns slow-corner clock-to-Q leaves about 10 ns per cycle. Frees about 3,100 flops, but brings back the old plan’s top risk | SRAM integration risk (placement, power stripes, LVS, IR drop; only the 1024x8 macro is silicon-proven). Fallbacks: 256 x 32 macro, or four 1024 x 8 macros behind the same wrapper. Host IMEM access only while stopped |
| Sixteen 32-word pages, one 9-bit PC | Protocol breadth; switching speed | 5-bit jumps stay valid inside a page, so programs written in pioasm syntax load in any page unchanged; XT page bits let a long program span pages; pages are the unit of the LOADED bits and each profile's PAGES mask | A PAGES mask per profile replaces the 2-bit SLOT field |
| All baseline programs resident | Demo of several protocols; host link speed | UART TX, UART RX, SPI and I2C stay loaded; no reload to switch | Pages 4 to 15, about 380 words, are the room for stretch protocols |

### Concurrency and switching

| Decision | Constraint it answers | Why | Cost, or alternative rejected |
| --- | --- | --- | --- |
| One SM, protocols in sequence | Concurrency is a plus, not a rule; one month | One datapath and one read port; no cross-SM pin conflicts or shared-timing proofs | UART RX is deaf while SPI or I2C runs; old plan R7 dropped. Four SMs were the alternative |
| Four configuration profiles | Switching speed over a 5 MHz host link | A protocol switch is one CTRL write (about 6.4 us) instead of six or more | About 90 flops per profile |
| Each profile names its idle point (IDLE_PC); STATUS.IDLE = stalled there | Safe switching | IDLE means “between frames”, so the host knows when a switch cannot cut a transfer. Naming the PC covers receivers that idle on a WAIT, and ignores autopull stalls inside a frame | Every program needs an idle point, set in IDLE_PC when porting |
| Full clear, FIFO flush and ENTRY\_PC load on restart | Verification; safe switching | Every run starts from a known state, and no word from the previous protocol leaks into the next one | To preload TX, the host writes CTRL {RESTART}, then TXF, then CTRL {ENABLE} |
| SM stays a separate RTL module | Area favored; concurrency a plus | A second SM can be added later under the growth gate | None |

### Pins and safety

| Decision | Constraint it answers | Why | Cost, or alternative rejected |
| --- | --- | --- | --- |
| PIN\_EN mask instead of per-pin owner fields | One SM | Ownership reduces to “may the SM drive this pin” | None |
| Park levels loaded on every restart | Sequential protocols on shared pins | Inactive buses hold a defined idle level, so far devices see no false start bits or chip selects | Amends old plan R6: stop and fault return pins to park levels, not always released |
| Open-drain mask per pin | I2C needs it | A pin set open-drain can never be driven high, whatever the program does | Small fabric logic |
| Fault injector kept | Unique capabilities judged | Run an unmodified program and corrupt one exact moment to test how devices handle errors | Fabric logic as in the old plan |
| Explicit reset of every flop, memory valid bit and pin latch | Flops do not power up at 0; deselection loses state | Known state after rst\_n; PAGE\_STATUS.LOADED tells the host a reload is needed | Reset fan-out area |

### Growth order for spare area

The judges favor designs that use the area, and the estimate is 5 to 8K cells of the nominal 32K plus the SRAM macro. Spend spare area in this order, each only under the growth gate in step 10: 16-deep FIFOs (eases host-link load), a 1024 x 32 macro (stretch protocols stay resident), then a second SM (concurrent UART RX).

## Build instructions

Work in this order. Each step has a completion check; do not start a step that depends on an open check.

1. **Set up the repository and run the empty flow.**
   - Create the repo from the Tiny Tapeout IHP Verilog template (its main branch targets CMOS5L), set the size to 8x4 in info.yaml, and run it unchanged through GDS and precheck.
   - Lay out isa/, model/, programs/, src/, test/, formal/, docs/.
   - Why: flow and precheck problems surface before any RTL depends on them.
   - Done when: template precheck is green in CI.
2. **Freeze the ISA as one source file.**
   - Write isa/instructions.json from docs/isa.md: XT fields, the borrowed core encodings, EXT sub-ops, and every reserved form (PG non-zero outside JMP; OPX non-zero outside SET; EXT sub-op 100 to 111 and CRC bit source 11; WAIT src 10; WAIT JMPPIN idx[4:2] non-zero; WAIT GPIO or PIN index 8 to 31; IN src 100 and 101; OUT dst 111; MOV dst 100; MOV op 11; MOV src 100; SET dst other than 000, 001, 010, 100; PUSH/PULL [4:0] non-zero).
   - Generate isa\_pkg.sv for the RTL and the legality table for the model from it.
   - Why: RTL, model and assembler checks cannot disagree about what is legal.
   - Done when: generator runs in CI and a second person has reviewed the reserved list against docs/isa.md.
3. **Set up the toolchain and references.**
   - Build pioasm from the Pico SDK as a check on our assembler's encoder. Write the software model from docs/isa.md (`test/unit/sm_ref.py` is the start of it); an existing PIO emulator may be a starting point, but the model follows our docs, not the RP2350: reserved words and the page guard fault, no IRQ or EXEC, XT, EXT, pages, profiles, IDLE_PC, park levels, full clear and FIFO flush on restart.
   - Write programs/pioasm\_x.py, our assembler: pioasm syntax plus XT forms (far jumps, long delays, 13-bit SET) and EXT mnemonics, emitting 32-bit words. Its first test: on every plain program its low 16 bits equal pioasm's output (an encoder check, not a behavior claim).
   - Write the loader: assembler output plus a sidecar (.page, .opendrain) becomes a memory image. When several programs share a page, relocate their JMP targets by their offset in the page, as the Pico SDK does when it adds a program.
   - Write the RP2350 host driver for the SPI link (load, profile write, CTRL, FIFO access). It computes CLKDIV from a configured system clock and each program's SM cycles per bit (recorded in the program header), and SCK from the system clock (at most clk / 12).
   - Optional: run blink and uart\_tx on the RP2350 PIO and keep the traces under test/golden/ as a cross-check where our behavior coincides.
   - Why: the model is a reference written from the docs, not by the RTL author; the encoder check keeps the assembler honest.
   - Done when: the model runs blink and uart\_tx, and the assembler passes its pioasm encoder check.
4. **Measure the critical path first.**
   - Integrate the 512 x 32 SRAM macro on its own first (placement, ExtendPowerStripes, precheck, LVS, IR drop), then place a minimal SM with it. Check SRAM Q to decode to stall check to next-PC to SRAM address, and SRAM Q to pin latch to fabric to pad register, post-route, at 60 MHz.
   - Why: the whole timing contract assumes one-cycle fetch to pad; post-route is the only number the rules accept.
   - Done when: 60 MHz closes, or the team picks the fallback (256 x 32 macro, register after the fabric, 48 MHz, or four 1024 x 8 macros if the 512 x 32 macro will not integrate).
5. **Build the SM core.** Add one feature at a time, each with a test against the emulator.
   1. clkdiv: 16.8 accumulator, INT = 0 means 65,536, cleared on restart.
   2. pio\_imem: SRAM wrapper (512 x 32, synchronous read at the next PC, host port only while stopped, LOADED bit per page). Tests simulate IHP's behavioral model of the macro.
   3. pio\_sm minimum: 9-bit PC with next-PC fetch, XT page jumps, 9-bit delay and 13-bit SET literal, wrap, JMP, SET, MOV, WAIT (including JMPPIN), delay and side-set (side-set applies even when the instruction stalls). Check: blink matches the model and the expected waveform exactly.
   4. Shift path: OSR, ISR, shift counts, IN, OUT, PUSH, PULL, autopush, autopull, thresholds (0 means 32).
   5. FIFOs: 4 x 32 each, joinable to 8, flushed on every RESTART, STATUS\_SEL and STATUS\_N for MOV STATUS, FDEBUG sticky flags.
   6. FAULTED state on any reserved word and on the page guard, with PC left on the bad word and the cause reported; IDLE at IDLE\_PC.
   7. EXT: CRC and POLY registers, CRC step in both directions, OSR sources that look through autopull, IN\_LAST, CRCLD, CRCRD, FITRIG pulse. Check: CRC-5/USB, CRC-16/USB, CRC-15/CAN, CRC-8/MAXIM, CRC-32 vectors, parity of all 256 bytes, and CRC across autopull and autopush boundaries match the model.
   - Done when: random legal programs match the emulator every cycle (PC, registers, FIFOs, pins) and random illegal words always fault.
6. **Add profiles, pins and the fabric.**
   - profile\_regs (four profiles), CTRL (ENABLE, RESTART, PROFILE in one write), PIN\_EN, PINCFG (open-drain, SYNC\_BYPASS), PARK.
   - Pin latches: park load on restart, pins outside PIN\_EN held at park levels, side-set wins over OUT, SET or MOV to the same pin (our decision).
   - gpio\_fabric in this order: pin enable, open-drain map, fault injector, park and state gating, one pad register. Two-flop input sync, marked so tools keep them.
   - Done when: formal proves no open-drain pin is ever driven high and no pin outside PIN\_EN is ever driven.
7. **Add the host interface.**
   - host\_spi (mode 0, 16-bit header and words) and register\_map: banks 0 to 3 profiles, bank 4 SM, bank 7 global, banks 5 and 6 refused; every refusal rule sets HOST\_ERR; HOST16 packing; burst on TXF, RXF and IMEM\_DATA (two transfers per 32-bit word, readable, refused while running).
   - Keep the 4-cycle response contract from the old plan.
   - Keep both halves of a 32-bit host word in one CS frame. Accept or refuse TXF on the lower half, keep one RXF result for both halves, and discard unfinished pairs at frame end. A burst can include multiple complete words. [Host register map](rtl-modules/register_map.md#32-bit-data-transfers)
   - Done when: UART TX and SPI run end to end through the real host pins in cocotb.
8. **Add the fault injector.** Port it from the old plan Section 6, reading “owner” as “the SM, if the pin is in PIN\_EN”. Add the trigger-source bit (FI\_CFG[9]) so EXT FITRIG events can replace pin edges. Done when: it flips one chosen UART bit and fakes an I2C ACK in simulation.
9. **Port the programs (can run alongside steps 4 to 8).**
   - uart\_tx, uart\_rx, spi\_cpha0 and spi\_cpha1, i2c from pico-examples. Replace each IRQ with a PUSH of a flagged word; replace I2C's `out exec` with fixed START/STOP/repeated-START routines selected by `out pc`, and change the host I2C driver to send routine offsets; add an idle point and set IDLE\_PC; put SPI CS on side-set or SET. XT and EXT may be used freely.
   - SPI CPOL: assemble two variants with side-set literals flipped. This keeps the RTL pure PIO; an output-invert mask in PINCFG is the alternative.
   - Confirm word counts and page packing (I2C in page 0; UART TX, UART RX, SPI in page 1) and compute each CLKDIV.
   - Keep a list of every edit for the write-up; credit pico-examples under BSD-3-Clause.
   - Status (Dec 27, 2026): ported in programs/ (uart_tx, uart_rx, spi_cpha0_cs, spi_cpha1_cs, i2c), with the assembler and loader from step 3. Word counts: i2c 27 (page 0); uart_tx 4, uart_rx 10 and SPI mode 0 11 (page 1, 25 words); SPI modes 1 and 2 (page 2) and mode 3 (page 3), 11 each. CLKDIVs and the full edit list are in programs/README.md. Two edits go beyond the list above. The SPI CS programs replace `jmp !osre`, which relies on RP2350 background autopull, with a TX-level test (`mov y, status`), and reload their bit counter from a SET literal. I2C keeps autopush on, because the register map refuses profile writes while running, and its host driver discards the echoes of written bytes. Checked on pio_sm in lockstep with the model (test/unit/test_programs_sm.py) and end to end through the host pins (test/test_programs.py).
10. **Lay out the full block and apply the growth gate.** Lay out the SRAM macro, 4 profiles and the SM for real area. Add a growth item (16-deep FIFOs, then a 1024 x 32 macro, then a second SM) only if all baseline programs pass in RTL, a measurement shows the need, layout still closes, and the model and tests are updated first.
11. **Freeze features and sign off.** After feature freeze, bug fixes only. Then gate-level simulation of every program, timing at all corners, precheck on a tagged commit, write-up with AI-use statement, demo, and submission with time to spare before the deadline.

## Verification plan

Verification is judged and the write-up is weighed heavily, so every layer below produces evidence for the write-up. The RTL author should not be the only verifier.

| Layer | What it checks | Why this layer |
| --- | --- | --- |
| Software reference | Random legal programs (XT and EXT included) on RTL and the model together, compared every cycle; random illegal words and pages outside PAGES must fault | The model is written from the docs, not by the RTL author; this is the main behavioral check |
| RP2350 cross-check (optional) | Programs whose behavior coincides with the RP2350 (no XT, EXT or autopull refill timing) compared on pin traces | An independent implementation of the same ideas; a mismatch is a reason to look, not a requirement to match |
| Protocol checkers | UART, SPI modes 0 to 3, I2C 100 and 400 kHz with stretching, through the real host pins in cocotb, plus one third-party checker per protocol | Shows the protocols work as a device would see them |
| Switching test | Cycle all four profiles with random traffic; every inactive pin holds its park level; no glitch at the switch | Covers the one behavior that sequential operation adds |
| Host interface | Bursts, partial transfers and pairs, FIFO availability changing between halves, read look-ahead, IMEM page loads across frames, SCK phase sweep, FIFO access while running | Check refusal handling, word alignment, and recovery at the next frame |
| Formal | FIFO counts in range and order kept; a stalled instruction changes nothing but the stall and idle flags; open-drain never driven high; pins outside PIN\_EN never driven (against the registered PIN\_EN); stop and fault return pins to park | Safety rules should be proven, not sampled |
| Planted bugs | Off-by-one delay, wrong shift direction, missing PIN\_EN check, side-set precedence swapped; each must fail a test | Measures how good the tests are; results go in the write-up |
| Physical | Gate-level simulation of every program; timing at all corners; SRAM LVS and IR drop; precheck | Recommended by the competition; catches reset and X-propagation bugs |

Bring-up on silicon follows the same order as the RTL: read ID, load blink, check the square wave, then UART TX, then the rest.

## Risks and open questions

| Risk | Fallback |
| --- | --- |
| SRAM-to-next-PC or SRAM-to-pad path misses 60 MHz post-route | 256 x 32 macro (1.3 ns faster), register after the fabric (all outputs one cycle later), or 48 MHz with dividers recomputed |
| UART RX misses bytes while SPI or I2C runs, weakening the demo | Make UART RX the default profile between transfers; RTS on a parked pin; second SM if area allows |
| Design uses too little area | Growth list: 16-deep FIFOs, 1024 x 32 macro, second SM |
| A pico-examples program relies on RP2040 behavior we changed (IRQ, EXEC, GPIO invert, restart, autopull timing) | Edit the program and list the edit in the write-up |
| PIO naming or licensing | Call the design “PIO-inspired”; credit pico-examples (BSD-3-Clause; confirm the license text) |
| Schedule slips | Cut stretch protocols first, then 400 kHz I2C; never cut verification or the write-up |

Open questions to settle by measurement:

- [ ] Does the 512 x 32 SRAM macro integrate cleanly (precheck, LVS, IR drop), and does 60 MHz close post-route with next-PC fetch? (step 4)
- [ ] Real area of the full block, and how much spare area remains? (step 10)
- [x] Exact word counts of the four baseline programs and the page packing, including I2C's routines (step 9): see programs/README.md
- [ ] SPI receive limits with and without sync bypass at CLKDIV 1 and 2
- [x] Side-set versus OUT/SET precedence on the same pin: decided, side-set wins (our rule, not checked against the RP2350)
- [x] CPOL: two program variants, assembled from one source with `-D CPOL=1` (step 9)

## Sources

- [Jane Street protocol emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/), read Dec 18, 2026
- docs/isa.md, instruction set and instruction memory v4 (Dec 21, 2026)
- PIO-Style Protocol Engine: Brief and ISA and Microarchitecture (Dec 16, 2026), superseded history for the 16-bit flop design
- [IHP SG13G2 SRAM timing files](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/main/ihp-sg13g2/libs.ref/sg13g2_sram/lib) and [Tiny Tapeout memory options](https://tinytapeout.com/specs/memory)
- Protocol Emulator ASIC Project Plan (Dec 16, 2026), still the source for the fault injector (Section 6) and host link (Sections 7 and 8)
