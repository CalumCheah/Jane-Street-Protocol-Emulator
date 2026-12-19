---
module: pio_imem
file: src/pio_imem.sv
parent: tt_um_pio_engine
instance: u_imem
connects_to: [pio_unit, register_map]
build_step: 5.2
tags: [instruction memory, flip-flop memory, slots, loaded, fetch, critical path]
---
# pio_imem

128 x 16 flip-flop instruction memory in four aligned 32-word slots. One combinational read port, one host write port, LOADED bit per slot. Write the read mux as a 32:1 mux per slot followed by a 4:1 slot mux, matching the timing contract.

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `N_SLOTS` | 4 | Growth: 8 (address becomes 8 bits) |
| `SLOT_WORDS` | 32 | Fixed by the 5-bit JMP field |

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `rd_addr` | in | 7 | pio_unit.imem_addr | {SLOT, PC} |
| `rd_data` | out | 16 | pio_unit.imem_data | Word, same cycle (combinational) |
| `wr_en` | in | 1 | register_map.imem_we | Host write |
| `wr_addr` | in | 7 | register_map.imem_waddr | Word address |
| `wr_data` | in | 16 | register_map.imem_wdata | Word |
| `load_abort` | in | 1 (pulse) | register_map.imem_load_abort | Ends a load in progress |
| `loaded` | out | 4 | register_map.imem_loaded | LOADED per slot |

## LOADED rules

- Write to word 0 of a slot starts a load (one `load_run` bit).
- In-order writes continue it (address only changes by increment or IMEM_ADDR write).
- `load_abort` ends it.
- Write to word 31 while loading sets LOADED for that slot. Later writes keep it set. Only reset clears it.
