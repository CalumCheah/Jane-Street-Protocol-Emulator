# AGENT.md

Instructions for coding agents (Claude Code, Codex) working in this repository.

## What this is

A Tiny Tapeout (IHP 130 nm CMOS5L, 8x4 tiles) entry for the Jane Street protocol emulator ASIC competition. It is one RP2040-PIO-compatible state machine with IRQ removed, running at 60 MHz (48 MHz fallback) from a 128-word flip-flop instruction memory in four 32-word slots, with four configuration profiles, park levels, open-drain pins and a fault injector. An RP2350 host loads programs and talks to the chip over SPI. pioasm is the assembler. The submission is due Jan 18, 2027, 11:59 p.m. AoE.

## Where to look

| Need | Read |
| --- | --- |
| Port names, widths, directions, peers of a module | `docs/rtl-modules/<module>.md` |
| Module list, instance tree, shared conventions, open interface questions | `docs/rtl-modules/README.md` |
| Types (`profile_t`, `dec_t`, `fi_cfg_t`, `sm_state_e`), constants, helpers | `docs/rtl-modules/pkg_pio_pkg.md` |
| Opcodes, operand enums, reserved encodings | `docs/rtl-modules/pkg_isa_pkg.md`, `isa/instructions.json` |
| Host registers, banks, refusal rules, HOST_ERR causes | `docs/rtl-modules/register_map.md` |
| Build order, behavior and the reason behind each decision | `docs/pio-engine-build-instructions.md` |

Read the module's file in `docs/rtl-modules/` before writing or changing that module, and read the file of every peer you connect to. Don't load the whole folder up front; open only the files the task touches. Each file's front matter (`connects_to`, `build_step`, `tags`) tells you which others are relevant.

## Rules for RTL

**Follow the module structure and I/O exactly.**

- One module per file, at the path given in its doc (`src/<module>.sv`, top in `src/project.v`). Keep `src/` flat, as in the Tiny Tapeout template.
- Use the instance tree in `docs/rtl-modules/README.md` as written: same modules, same parents, same instance names (`u_rst`, `u_spi`, `u_regs`, `u_prof`, `u_imem`, `u_sm0`, `u_div`, `u_core`, `u_dec`, `u_fifo`, `u_pins`, `u_fi`, `u_fab`).
- Port names, widths, directions and parameters must match the module's doc. Don't add, drop, rename or widen ports on your own.
- If an interface really has to change, update the docs for **both** ends of the connection (and `pkg_pio_pkg.md` for type changes) in the same commit as the RTL, and say why in the commit message.
- Logic belongs in the module the docs assign it to. For example, PIN_EN, open-drain and park gating live in `gpio_fabric` and `pio_pin_latch`, never in `pio_sm`; refusal rules live only in `register_map`; `tt_um_pio_engine` is wiring only.
- Every new source file goes into `source_files` in `info.yaml`, or the flow won't see it.

**Conventions from the docs (apply everywhere).**

- One clock domain, `clk`. External inputs enter only through `sync_2ff`. Host SCK is oversampled, never used as a clock.
- `rst_n` comes from `reset_sync` and is used as a synchronous active-low reset. Give every flop an explicit reset value; flops do not power up at 0.
- Suffixes: `_q` flop, `_d` next value, `_n` active low, `_we` write enable, `_pulse` one-cycle strobe.
- Pin vectors are 8 bits, bit i is `uio[i]`.
- SystemVerilog subset only: packages, enums, packed structs, functions. No interfaces, no unpacked-array ports, no `initial` blocks in synthesizable code. Code must parse in both Icarus (`-g2012`) and Yosys.
- `src/isa_pkg.sv` is generated from `isa/instructions.json` by `isa/gen_isa.py`. Never edit it by hand; edit the JSON and regenerate.

**Behavior that is easy to get wrong.**

- One instruction per SM cycle, no pipeline. Fetch from `{SLOT, PC}` is combinational in the same cycle; every instruction takes 1 + delay cycles.
- Reserved encodings put the SM in FAULTED with PC on the bad word and apply no side-set. This differs from RP2040.
- Side-set applies even when the instruction stalls. A stalled instruction changes nothing else, and its delay does not start.
- Counts and thresholds of 0 mean 32; CLKDIV INT of 0 means 65,536.
- RESTART clears X, Y, ISR, OSR, counters, delay, pending EXEC and the divider, loads ENTRY_PC and loads park levels into the pin latches.
- An open-drain pin is never driven high, and a pin outside PIN_EN is never driven. These are formal properties; don't add a path around them.
- The PC-to-pad path must close at 60 MHz post-route. Keep the IMEM read as a 32:1 mux per slot followed by a 4:1 slot mux, and don't add logic to that path without saying so.

Where the docs leave a behavior open, use the assumed answers listed under "Open interface questions" in `docs/rtl-modules/README.md`. If something is still unclear, stop and ask rather than invent behavior.

## Tests and verification

- Each feature lands with a test. Unit and integration tests are cocotb under `test/`; run them with `cd test && make -B`, and gate-level with `make -B GATES=yes`.
- The references are the RP2350 PIO (traces under `test/golden/`) and the wrapped software PIO emulator in `model/`. A change to SM behavior must keep RTL and model matching cycle by cycle (PC, registers, FIFOs, pins).
- Formal properties go in `formal/`. Don't weaken a property or skip a test to get a pass; fix the RTL or report the failure.
- When a test fails, rerun only the failing tests while fixing, then the full suite once before committing.

## Repository layout

```text
isa/        instructions.json and the generator for src/isa_pkg.sv
model/      software PIO emulator wrapper (our differences from RP2040)
programs/   .pio sources, sidecars (.slot, .opendrain), loader
src/        RTL, flat (project.v is the Tiny Tapeout top)
test/       cocotb tests, golden traces
formal/     formal properties and scripts
docs/       build instructions, rtl-modules/ interface reference, info.md
info.yaml   Tiny Tapeout config (8x4 tiles, source_files)
```

## Working style

- Follow the build order in `docs/pio-engine-build-instructions.md`. Don't start a step whose prerequisite check is still open.
- Keep changes small and focused on one module or feature. Don't refactor unrelated code.
- Port programs from pico-examples with minimal edits (IRQ becomes a PUSH of a flagged word, add a blocking-PULL idle point) and record every edit in the program's header comment for the write-up. Credit pico-examples under BSD-3-Clause.
- Call the design "PIO-compatible", not "PIO".
