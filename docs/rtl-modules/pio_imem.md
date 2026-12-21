---
module: pio_imem
file: src/pio_imem.sv
parent: tt_um_pio_engine
instance: u_imem
children: [RM_IHPSG13_1P_512x32_c2_bm_bist (u_sram), or a flop array when USE_SRAM = 0]
connects_to: [pio_unit, register_map]
build_step: 4, 5.2
tags: [instruction memory, sram, macro, synchronous read, pages, loaded, fetch, critical path, fallback]
---
# pio_imem

512 x 32 instruction memory in one IHP single-port SRAM macro (ISA v4, see `docs/isa.md`). Reads are synchronous: the address is registered on a clock edge and the word is valid one clock-to-Q later (6.4 ns at the slow corner), for use during the following cycle. The SM drives `sm_addr` with its next PC, so this adds no cycle. The host shares the single port and may use it only while the SM is stopped. Tracks LOADED per 32-word page.

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `DEPTH` | 512 | Words. 256 is the timing fallback (RM_IHPSG13_1P_256x32); 1024 the growth option |
| `AW` | 9 | Address width, log2(DEPTH) |
| `USE_SRAM` | 1 | 0 = 128 x 32 flop array with identical synchronous-read behavior (integration fallback, and fast simulation) |

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `sm_addr` | in | 9 | pio_unit.imem_addr | Next PC; registered by the memory on this edge |
| `sm_rdata` | out | 32 | pio_unit.imem_data | Word at the address registered on the previous edge |
| `host_own` | in | 1 | register_map.imem_host_own | SM is STOPPED or FAULTED: host may use the port |
| `host_we` | in | 1 | register_map.imem_we | Host write (second half-word arrived) |
| `host_re` | in | 1 | register_map.imem_re | Host read request |
| `host_addr` | in | 9 | register_map.imem_addr | IMEM_ADDR |
| `host_wdata` | in | 32 | register_map.imem_wdata | Word |
| `host_rdata` | out | 32 | register_map.imem_rdata | Read data, valid the cycle after `host_re` |
| `load_abort` | in | 1 (pulse) | register_map.imem_load_abort | Ends a load in progress |
| `loaded` | out | 16 | register_map.imem_loaded | LOADED per 32-word page |

## Rules

- Port mux: `host_own` selects the host address and enables; otherwise the SM address with read enable every cycle. `register_map` never raises `host_we` or `host_re` unless `host_own` is high.
- Macro tie-offs: byte mask all ones, BIST inputs inactive, `A_DLY` as in Tiny Tapeout's IHP SRAM example. Keep the macro placement and `ExtendPowerStripes` settings in the flow config.
- SRAM powers up with random contents; LOADED is the only proof a page was written.
- LOADED: a write to word 0 of a page starts a load; in-order writes continue it; `load_abort` ends it; a write to word 31 while loading sets LOADED for that page. Only reset clears it.
- Never place logic between the macro output and `sm_rdata`; the decode path starts at the macro's Q.
