---
module: pio_imem
file: src/pio_imem.sv
parent: tt_um_pio_engine
instance: u_imem
children: [RM_IHPSG13_1P_512x32_c2_bm_bist (u_sram)]
connects_to: [pio_unit, register_map]
build_step: 4, 5.2
tags: [instruction memory, sram, macro, synchronous read, pages, loaded, fetch, critical path]
---
# pio_imem

512 x 32 instruction memory in one IHP single-port SRAM macro (ISA v4, see `docs/isa.md`). Reads are synchronous: the address is registered on a clock edge and the word is valid one clock-to-Q later (6.4 ns at the slow corner), for use during the following cycle. The SM drives `sm_addr` with its next PC, so this adds no cycle. The host shares the single port and may use it only while the SM is stopped. Tracks LOADED per 32-word page.

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `DEPTH` | 512 | Words. Only 512 is wired up; 256 (RM_IHPSG13_1P_256x32) is the timing fallback and 1024 the growth option, each added when picked. Other values fail elaboration |
| `AW` | 9 | Address width, log2(DEPTH) |

SRAM macros only: there is no flop memory, in silicon or in simulation.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `sm_addr` | in | 9 | pio_unit.imem_addr | Next PC; registered by the memory on this edge |
| `sm_rdata` | out | 32 | pio_unit.imem_data | Word at the address registered on the previous edge |
| `host_own` | in | 1 | register_map.imem_host_own | SM is STOPPED or FAULTED: host accesses are allowed. Permission only; it does not switch the port mux by itself |
| `host_we` | in | 1 (pulse) | register_map.imem_we | Complete host write after both halves have arrived in one CS frame |
| `host_re` | in | 1 (pulse) | register_map.imem_re | Host read request, one cycle |
| `host_addr` | in | 9 | register_map.imem_addr | IMEM_ADDR |
| `host_wdata` | in | 32 | register_map.imem_wdata | Word |
| `host_rdata` | out | 32 | register_map.imem_rdata | Read data, valid only in the cycle after `host_re`; the SM re-read replaces it on the next edge |
| `load_abort` | in | 1 (pulse) | register_map.imem_load_abort | Ends a load in progress on an IMEM_ADDR write or an accepted IMEM_DATA read-half commit |
| `loaded` | out | 16 | register_map.imem_loaded | LOADED per 32-word page |

## Rules

- Port mux: the host gets the port only in a cycle where it reads or writes. In every other cycle, stopped or running, the SM address is read:

```systemverilog
wire          host_sel = host_own & (host_we | host_re);
wire [AW-1:0] mem_addr = host_sel ? host_addr : sm_addr;
wire          mem_we   = host_sel & host_we;
wire          mem_re   = ~mem_we;
```

- Why not mux on `host_own`: it is still high on the edge where RESTART or ENABLE takes effect, so the SRAM would miss ENTRY_PC (or the resume PC) and the first instruction would be a stale word. With this mux, that edge registers `sm_addr`, and the cycle after any host access re-reads the current PC.
- `register_map` never raises `host_we` or `host_re` unless `host_own` is high, nor in a cycle where RESTART or ENABLE takes effect. Assert both.
- Tests: RESTART into a different profile; resume right after a host read of another address; resume right after a host write to the word at `pc`. The first instruction must be the right word in each.
- Macro tie-offs: `A_MEN` = 1, `A_BM` all ones (whole-word writes), `A_DLY` = 1 (IHP's model stops the simulation otherwise), BIST off (`A_BIST_EN` = 0, other BIST inputs 0). `A_REN` = not writing, so a write cycle leaves the read data unchanged (no write-through). Keep the macro placement and `ExtendPowerStripes` settings in the flow config.
- Simulation: IHP's behavioral model (`RM_IHPSG13_1P_512x32_c2_bm_bist.v` and `RM_IHPSG13_1P_core_behavioral_bm_bist.v` from IHP-Open-PDK `ihp-sg13g2/libs.ref/sg13g2_sram/verilog`, which `sg13cmos5l_sram` links to). Both files are copied unchanged into `src/` from commit `e73adb4045731ddec21634146d536380057f6a26`; they are for simulation only and stay out of `source_files` in `info.yaml`, since the flow places the macro itself. Compile with `FUNCTIONAL` defined; Yosys reads it with `-lib` as a blackbox.
- SRAM powers up with random contents; LOADED is the only proof a page was written.
- LOADED: a write to word 0 of a page starts a load and clears that page's LOADED bit; in-order writes continue it; any other write, or `load_abort`, ends it; a write to word 31 while loading sets LOADED for that page. So a reload that stops part way leaves the page marked not loaded. A write to any other word of a loaded page (a patch) keeps LOADED. Reset clears every bit. A word-0 write in the same cycle as `load_abort` still starts a new load.
- A page load can span SPI frames at word boundaries. The register map discards any unmatched write half at frame end, so the host can retry that word without setting IMEM_ADDR again. Setting IMEM_ADDR ends the current load sequence, so restart at word 0 when reloading a page that needs to become LOADED. [Register map](register_map.md#32-bit-data-transfers)
- Never place logic between the macro output and `sm_rdata`; the decode path starts at the macro's Q.
