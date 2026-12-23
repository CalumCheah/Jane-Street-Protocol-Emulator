---
module: pio_pkg
kind: package
file: src/pio_pkg.sv
used_by: [all modules]
tags: [types, struct, profile, enum, constants]
---
# pio_pkg (hand-written package)

Shared constants, types and helper functions. Struct fields are listed MSB first (packed order).

## Constants

| Name | Value | Meaning |
| --- | --- | --- |
| `N_PINS` | 8 | Protocol pins (uio) |
| `INSTR_W` | 32 | Instruction word: XT [31:16] + PIO core [15:0] |
| `IMEM_WORDS` | 512 | SRAM words; PC is 9 bits (timing fallback: 256 x 32 macro) |
| `PC_W` | 9 | log2(IMEM_WORDS) |
| `N_PAGES` | 16 | 32-word pages (loader convention, PAGES masks, LOADED bits) |
| `PAGE_WORDS` | 32 | Words per page |
| `N_PROFILES` | 4 | Profile banks |
| `FIFO_DEPTH` | 4 | Per direction (growth: 16) |
| `CHIP_ID` | 16'h5045 | ID register |

## Types

### sm_state_e (logic [1:0])

`SM_STOPPED`=2'd0, `SM_RUNNING`=2'd1, `SM_FAULTED`=2'd3 (2'd2 unused).

### fault_cause_e (logic [1:0])

Why the SM is FAULTED; read as STATUS[7:6]. `FAULT_NONE`=2'd0 (not faulted), `FAULT_RESERVED`=2'd1 (reserved encoding at PC), `FAULT_PAGE`=2'd2 (PC in a page outside the profile's PAGES); 2'd3 unused.

### execctrl_t (45 bits)

| Field | Width | Reset |
| --- | --- | --- |
| pages | 16 | 16'h0001 (pages the program uses) |
| wrap_bottom | 9 | 0 |
| wrap_top | 9 | 511 |
| jmp_pin | 3 | 0 |
| side_en | 1 | 0 |
| side_pindir | 1 | 0 |
| status_sel | 1 | 0 (0 = TX level, 1 = RX level) |
| status_n | 4 | 0 |
| host16 | 1 | 0 (EXECCTRL2[7]: 16-bit host FIFO transfers) |

### shiftctrl_t (16 bits)

| Field | Width | Reset |
| --- | --- | --- |
| autopush | 1 | 0 |
| autopull | 1 | 0 |
| push_thresh | 5 | 0 (0 means 32) |
| pull_thresh | 5 | 0 (0 means 32) |
| in_shiftdir | 1 | 1 (right) |
| out_shiftdir | 1 | 1 (right) |
| fjoin_tx | 1 | 0 |
| fjoin_rx | 1 | 0 |

### pinctrl_t (23 bits)

| Field | Width | Reset |
| --- | --- | --- |
| out_base | 3 | 0 |
| out_count | 4 | 0 (0 to 8) |
| set_base | 3 | 0 |
| set_count | 4 | 0 (0 to 8) |
| sideset_base | 3 | 0 |
| sideset_count | 3 | 0 (0 to 5, includes enable bit) |
| in_base | 3 | 0 |

### profile_t (126 bits)

| Field | Type / width | Reset |
| --- | --- | --- |
| entry_pc | 9 | 0 |
| idle_pc | 9 | 0 (STATUS.IDLE = stalled with PC == idle_pc) |
| clkdiv_int | 16 | 1 (0 means 65,536) |
| clkdiv_frac | 8 | 0 |
| exec | execctrl_t | see above |
| shift | shiftctrl_t | see above |
| pins | pinctrl_t | see above |

### fi_cfg_t (58 bits)

| Field | Width | Meaning |
| --- | --- | --- |
| trig_src | 1 | 0 pin edges, 1 EXT FITRIG events |
| target | 3 | Pin to disturb |
| trigger | 3 | Pin whose edges are counted |
| edge_rising | 1 | 1 rising, 0 falling |
| mode | 2 | 0 low, 1 high, 2 release, 3 invert |
| count | 16 | Edges to count, 1 to 65,535 |
| delay | 16 | Cycles after the last edge, 0 to 65,535 |
| width | 16 | Disturbance cycles, 1 to 65,535 |

## Functions

| Function | Signature | Meaning |
| --- | --- | --- |
| `rotl8` | `(logic [7:0] v, logic [2:0] base) -> logic [7:0]` | Rotate left by base (program-relative to absolute pins) |
| `rotr8` | `(logic [7:0] v, logic [2:0] base) -> logic [7:0]` | Rotate right by base (absolute pins to program-relative) |
| `range_mask8` | `(logic [2:0] base, logic [3:0] count) -> logic [7:0]` | `count` pins from `base`, wrapping modulo 8 |
| `profile_reset` | `() -> profile_t` | Reset values above |
