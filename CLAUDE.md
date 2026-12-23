# AGENT.md

Instructions for coding agents (Claude Code, Codex) working in this repository.

## What this is

A Tiny Tapeout (IHP 130 nm CMOS5L, 8x4 tiles) entry for the Jane Street protocol emulator ASIC competition. It is one PIO-inspired state machine running ISA v4 (`docs/isa.md`): fixed 32-bit words made of a 16-bit extension half (XT: long delays, cross-page jumps, 13-bit SET literals, reserved room) and a 16-bit core that borrows the RP2350 PIO encoding, with IRQ, OUT EXEC and MOV EXEC removed and opcode 110 reused for EXT (CRC/parity and a fault-injector trigger). The RP2350 PIO is the starting point, not a conformance target: `docs/isa.md` and the model in `model/` define behavior, and we change PIO behavior wherever that makes the design simpler or safer. It runs at 60 MHz (48 MHz fallback) from a 512 x 32 IHP SRAM macro (synchronous read, fetched with the next PC) addressed by a 9-bit PC (sixteen 32-word pages), with four configuration profiles, park levels, open-drain pins and a fault injector. An RP2350 host loads programs and talks to the chip over SPI. Our assembler `programs/pioasm_x.py` accepts pioasm syntax plus XT and EXT forms; on plain programs its low 16 bits match pioasm's output, which is an assembler regression check, not a behavior claim. The submission is due Jan 18, 2027, 11:59 p.m. AoE.

## Where to look

| Need | Read |
| --- | --- |
| Port names, widths, directions, peers of a module | `docs/rtl-modules/<module>.md` |
| Module list, instance tree, shared conventions, open interface questions | `docs/rtl-modules/README.md` |
| Types (`profile_t`, `fi_cfg_t`, `sm_state_e`), constants, helpers | `docs/rtl-modules/pkg_pio_pkg.md` |
| Instruction set, EXT semantics, reserved encodings | `docs/isa.md` (authoritative), `docs/rtl-modules/pkg_isa_pkg.md`, `isa/instructions.json` |
| Host registers, banks, refusal rules, HOST_ERR causes | `docs/rtl-modules/register_map.md` |
| Build order, behavior and the reason behind each decision | `docs/pio-engine-build-instructions.md` |

Read the module's file in `docs/rtl-modules/` before writing or changing that module, and read the file of every peer you connect to. Don't load the whole folder up front; open only the files the task touches. Each file's front matter (`connects_to`, `build_step`, `tags`) tells you which others are relevant.

## Rules for RTL

**Follow the module structure and I/O exactly.**

- One module per file, at the path given in its doc (`src/<module>.sv`, top in `src/project.v`). Keep `src/` flat, as in the Tiny Tapeout template.
- Use the instance tree in `docs/rtl-modules/README.md` as written: same modules, same parents, same instance names (`u_rst`, `u_spi`, `u_regs`, `u_prof`, `u_imem`, `u_sm0`, `u_div`, `u_core`, `u_fifo`, `u_pins`, `u_fi`, `u_fab`).
- Port names, widths, directions and parameters must match the module's doc. Don't add, drop, rename or widen ports on your own.
- If an interface really has to change, update the docs for **both** ends of the connection (and `pkg_pio_pkg.md` for type changes) in the same commit as the RTL, and say why in the commit message.
- Logic belongs in the module the docs assign it to. For example, instruction decode is written inside `pio_sm` (there is no decode module), in the section order its doc gives; PIN_EN, open-drain and park gating live in `gpio_fabric` and `pio_pin_latch`, never in `pio_sm`; refusal rules live only in `register_map`; `tt_um_pio_engine` is wiring only.
- Every new source file goes into `source_files` in `info.yaml`, or the flow won't see it.

**Conventions from the docs (apply everywhere).**

- One clock domain, `clk`. External inputs enter only through `sync_2ff`. Host SCK is oversampled, never used as a clock.
- `rst_n` comes from `reset_sync` and is used as a synchronous active-low reset. Give every flop an explicit reset value; flops do not power up at 0.
- Suffixes: `_q` flop, `_d` next value, `_n` active low, `_we` write enable, `_pulse` one-cycle strobe.
- Pin vectors are 8 bits, bit i is `uio[i]`.
- SystemVerilog subset only: packages, enums, packed structs, functions. No interfaces, no unpacked-array ports, no `initial` blocks in synthesizable code. Code must parse in both Icarus (`-g2012`) and Yosys.
- `src/isa_pkg.sv` is generated from `isa/instructions.json` by `isa/gen_isa.py`. Never edit it by hand; edit the JSON and regenerate.

**Behavior that is easy to get wrong.**

- One instruction per SM cycle, no pipeline. The IMEM is a synchronous SRAM: `pio_sm` drives it with the next PC (`fetch_addr`), so the word for the next cycle is read on the edge that ends this one. Re-present the current PC whenever the SM does not advance. Every instruction takes 1 + delay cycles and jumps cost nothing.
- The host may touch IMEM (read or write) only while the SM is not RUNNING; the SRAM has one port.
- Reserved encodings put the SM in FAULTED with PC on the bad word and apply no side-set. IRQ, OUT EXEC, MOV EXEC and the RP2350 RX-FIFO random-access forms are reserved. Issuing from a page outside the active profile's PAGES faults the same way (fault cause FAULT_PAGE).
- A fault clears CTRL.ENABLE (`register_map`); CLEAR only returns the SM to STOPPED, and the host must enable it again.
- There is no EXEC latch and no host INSTR: the SRAM word is the only instruction source.
- EXT (opcode 110) is ours: CRC and POLY registers live in `pio_sm` and clear on RESTART. The only EXT stall: CRC from an OSR bit when autopull must refill first and TX is empty, which stalls exactly as the following OUT would. Follow the equations in `docs/isa.md` exactly.
- Side-set applies even when the instruction stalls. A stalled instruction changes nothing else, and its delay does not start.
- Counts and thresholds of 0 mean 32; CLKDIV INT of 0 means 65,536.
- RESTART clears X, Y, ISR, OSR, counters, delay, CRC, POLY and the divider, flushes both FIFOs, loads ENTRY_PC and loads park levels into the pin latches. No instruction runs in the RESTART cycle.
- An open-drain pin is never driven high, and a pin outside PIN_EN is never driven. These are formal properties; don't add a path around them.
- Two paths must close at 60 MHz post-route: SRAM Q to decode, stall/condition check and next-PC mux back to the SRAM address; and SRAM Q to decode, pin latch, fabric and pad register. Put nothing between the macro output and decode, and don't add logic to either path without saying so. Fallbacks, in order: 256 x 32 macro, register after the fabric, 48 MHz.
- `pio_imem` uses SRAM macros only (no flop memory). RTL tests simulate IHP's behavioral macro model, copied unchanged into `src/` from IHP-Open-PDK (simulation only, not in `source_files`); compile it with `FUNCTIONAL` defined.

Where the docs leave a behavior open, use the assumed answers listed under "Open interface questions" in `docs/rtl-modules/README.md`. If something is still unclear, stop and ask rather than invent behavior.

## Tests and verification

- Each feature lands with a test. Unit and integration tests are cocotb under `test/`; run them with `cd test && make -B`, and gate-level with `make -B GATES=yes`.
- The reference is the software model in `model/`, written from `docs/isa.md` (`test/unit/sm_ref.py` stands in for it until it exists), plus known vectors for CRC. A change to SM behavior must keep RTL and model matching cycle by cycle (PC, registers, FIFOs, pins). RP2350 traces are an optional cross-check for programs whose behavior happens to coincide; never change our behavior just to match them.
- Formal properties go in `formal/`. Don't weaken a property or skip a test to get a pass; fix the RTL or report the failure.
- When a test fails, rerun only the failing tests while fixing, then the full suite once before committing.

## Repository layout

```text
isa/        instructions.json and the generator for src/isa_pkg.sv
model/      software model of the SM (the behavioral reference)
programs/   .pio sources, sidecars (.page, .opendrain), pioasm_x.py assembler, loader
src/        RTL, flat (project.v is the Tiny Tapeout top)
test/       cocotb tests (optional RP2350 traces under test/golden/)
formal/     formal properties and scripts
docs/       build instructions, rtl-modules/ interface reference, info.md
info.yaml   Tiny Tapeout config (8x4 tiles, source_files)
```

## Working style

- Follow the build order in `docs/pio-engine-build-instructions.md`. Don't start a step whose prerequisite check is still open.
- Keep changes small and focused on one module or feature. Don't refactor unrelated code.
- Programs are assembled by `programs/pioasm_x.py`. XT and EXT forms are fine in any program, ported ones included.
- Port programs from pico-examples with whatever edits our ISA needs (IRQ becomes a PUSH of a flagged word, OUT EXEC becomes an `out pc` dispatch, add an idle point and set IDLE_PC) and record every edit in the program's header comment for the write-up. Credit pico-examples under BSD-3-Clause.
- Call the design "PIO-inspired", not "PIO".
