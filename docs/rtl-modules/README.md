---
doc: index
scope: PIO-style protocol engine, RTL module I/O reference
status: draft interfaces, no RTL implemented yet
---
# RTL module I/O reference

One file per RTL module. Each file gives the module's job, parameters and every port, with the peer that drives or consumes it. Use these as the interface contract when writing or reviewing RTL: port names and widths here should match the code. If the code has to change an interface, change the file for **both** ends of the connection in the same commit.

Source of truth for behavior: `docs/isa.md` (instruction set and instruction memory, v4) and `docs/pio-engine-build-instructions.md` (build steps and rationale). The Dec 16 Brief and ISA and Microarchitecture PDFs are superseded history (16-bit flop design); where they disagree with these files, these files win. These files only fix names, widths and directions.

## Conventions (apply to every file)

- Every module has `clk` and `rst_n` inputs. Port tables leave them out.
- `rst_n` is the output of `reset_sync`, active low, used as a synchronous reset. Every flop has an explicit reset value. Exceptions: `reset_sync` (asynchronous clear from the raw reset) and `sync_2ff` (asynchronous clear, so no gate sits between its stages).
- One clock domain (`clk`, 60 MHz baseline, 48 MHz fallback). External inputs enter only through `sync_2ff`.
- Suffixes: `_q` flop, `_d` combinational next value, `_n` active low, `_we` write enable, `_pulse` one-cycle strobe.
- Pin vectors are 8 bits; bit i is `uio[i]`.
- Types (`profile_t`, `fi_cfg_t`, `dec_t`, `sm_state_e`) are defined in `pio_pkg` (see `pkg_pio_pkg.md`).
- "Peer" column format: `module.port`. `top` means the Tiny Tapeout top level `tt_um_pio_engine`.
- SystemVerilog subset: packages, enums, packed structs, functions. No interfaces, no unpacked-array ports.
- Tool limits found with Icarus 12 and Yosys 0.33 (both must accept the code):
  - Refer to package items as `pkg::name`; Yosys rejects `import`.
  - No assignment patterns (`'{...}`).
  - No `$bits(pkg::type)`; take `$bits` of a signal instead.
  - No multi-dimensional packed arrays (`logic [N-1:0][31:0]`); use a flat vector indexed with `[i*32 +: 32]`.
  - Package functions must not fill a struct-typed local variable through member assignments; build the value as a concatenation.
  - Call zero-argument functions such as `pio_pkg::profile_reset()` from procedural code, not from a continuous `assign`.

## Index

| File | Module | Source file | Parent | Build step |
| --- | --- | --- | --- | --- |
| pkg_isa_pkg.md | isa_pkg (package) | src/isa_pkg.sv (generated) | n/a | 2 |
| pkg_pio_pkg.md | pio_pkg (package) | src/pio_pkg.sv | n/a | 5 |
| tt_um_pio_engine.md | tt_um_pio_engine | src/project.v | none | 1, 7 |
| reset_sync.md | reset_sync | src/reset_sync.v | top | 1 |
| sync_2ff.md | sync_2ff | src/sync_2ff.v | host_spi, gpio_fabric | 6 |
| host_spi.md | host_spi | src/host_spi.sv | top | 7 |
| register_map.md | register_map | src/register_map.sv | top | 7 |
| profile_regs.md | profile_regs | src/profile_regs.sv | top | 6 |
| pio_imem.md | pio_imem | src/pio_imem.sv | top | 4, 5.2 |
| pio_unit.md | pio_unit | src/pio_unit.sv | top | 5 |
| pio_clkdiv.md | pio_clkdiv | src/pio_clkdiv.sv | pio_unit | 5.1 |
| pio_sm.md | pio_sm | src/pio_sm.sv | pio_unit | 5.3 to 5.7 |
| pio_decode.md | pio_decode | src/pio_decode.sv | pio_sm | 5.3, 5.7 |
| pio_fifo_pair.md | pio_fifo_pair | src/pio_fifo_pair.sv | pio_unit | 5.5 |
| pio_pin_latch.md | pio_pin_latch | src/pio_pin_latch.sv | pio_unit | 6 |
| fault_injector.md | fault_injector | src/fault_injector.sv | top | 8 |
| gpio_fabric.md | gpio_fabric | src/gpio_fabric.sv | top | 6 |

## Instance tree

```text
tt_um_pio_engine
├── reset_sync         u_rst
├── host_spi           u_spi    (3 x sync_2ff: SCK, MOSI, CS_n)
├── register_map       u_regs
├── profile_regs       u_prof
├── pio_imem           u_imem   (RM_IHPSG13_1P_512x32 macro u_sram)
├── pio_unit           u_sm0
│   ├── pio_clkdiv     u_div
│   ├── pio_sm         u_core
│   │   └── pio_decode u_dec
│   ├── pio_fifo_pair  u_fifo
│   └── pio_pin_latch  u_pins
├── fault_injector     u_fi
└── gpio_fabric        u_fab    (8 x sync_2ff, one per uio pin)
```

## Open interface questions (assumed answers used in these files)

- Host INSTR while stopped runs once on the next system cycle, ignoring the divider; if it would stall it has no effect.
- CTRL.ENABLE without RESTART resumes at the current PC.
- Profile fields exceed one 16-bit register, so profile banks use extra addresses (08 PINCTRL2, 09 EXECCTRL2, 0A WRAP_TOP, 0B PAGES). See register_map.md.
- IMEM_DATA and INSTR take two 16-bit transfers per 32-bit word ([31:16] first). A partial pair is dropped and sets HOST_ERR cause 1.
- IMEM_DATA is readable while the SM is stopped (single-port SRAM shared with the host); all IMEM access is refused while RUNNING.
- Pads return to park one cycle after STOP or fault (fabric uses registered `running`).
- A reserved word applies no side-set; PUSH or PULL with bits [4:0] non-zero is reserved.
