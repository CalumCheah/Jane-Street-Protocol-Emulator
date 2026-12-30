---
module: pio_fifo_pair
file: src/pio_fifo_pair.sv
parent: pio_unit
instance: u_fifo
connects_to: [pio_sm, register_map (via pio_unit)]
build_step: 5.5
tags: [fifo, tx, rx, join, synchronous fifo, level]
---
# pio_fifo_pair

TX (host to SM) and RX (SM to host) FIFOs sharing one pool of 2 x FIFO_DEPTH 32-bit entries, so joining gives one direction the whole pool. Both sides are in the `clk` domain (synchronous FIFO). Every RESTART latches the join setting and flushes both FIFOs, so every run starts with empty FIFOs: no word from the previous protocol reaches the next one. To preload TX, the host writes CTRL {RESTART}, then TXF, then CTRL {ENABLE}.

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `FIFO_DEPTH` | 4 | Entries per direction when not joined (growth: 16, levels then need 5+ bits) |

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `join_tx` | in | 1 | cfg.shift.fjoin_tx | TX takes the whole pool; RX depth 0 |
| `join_rx` | in | 1 | cfg.shift.fjoin_rx | RX takes the whole pool; TX depth 0. With `join_tx` too, both FIFOs have depth 0 |
| `restart_pulse` | in | 1 | pio_unit.restart_pulse | Latch join setting and flush both FIFOs |
| `clear_tx` | in | 1 (pulse) | pio_unit.fifo_clear_tx | Empty TX |
| `clear_rx` | in | 1 (pulse) | pio_unit.fifo_clear_rx | Empty RX |
| `host_push` | in | 1 | pio_unit.txf_push | TX write |
| `host_wdata` | in | 32 | pio_unit.txf_wdata | TX word |
| `tx_full` | out | 1 | pio_unit.txf_full | TX cannot accept |
| `host_pop` | in | 1 | pio_unit.rxf_pop | RX read committed |
| `rx_head` | out | 32 | pio_unit.rxf_rdata | RX head word |
| `rx_empty` | out | 1 | pio_unit.rxf_empty | RX empty |
| `sm_pop` | in | 1 | pio_sm.tx_pop | TX read |
| `tx_head` | out | 32 | pio_sm.tx_head | TX head word |
| `tx_empty` | out | 1 | pio_sm.tx_empty | TX empty |
| `sm_push` | in | 1 | pio_sm.rx_push | RX write |
| `sm_wdata` | in | 32 | pio_sm.rx_wdata | RX word, presented in the cycle after its `sm_push` (see SM push timing) |
| `rx_full` | out | 1 | pio_sm.rx_full | RX cannot accept |
| `tx_level` | out | 4 | pio_sm, pio_unit.tx_level | TX entries 0 to 8 |
| `rx_level` | out | 4 | pio_sm, pio_unit.rx_level | RX entries 0 to 8 |

## FIFO rules (from the old plan)

- A word moves on an edge where valid and ready are both high, judged on the count at the start of the cycle.
- Full with push and pop together: the pop succeeds, the push does not.
- Empty with push and pop together: the push succeeds, the pop does not. No pass-through.
- Otherwise push and pop in the same cycle both succeed.
- A FIFO of depth 0 (the other one joined) reads as both full and empty. With both join bits set, both FIFOs have depth 0.
- `clear_tx`, `clear_rx` and the RESTART flush win over a push or pop in the same cycle.

## SM push timing

An RX push is split over two edges, so that `pio_sm` can drive `rx_wdata` from flops (timing; see `pio_sm` `rx_wdata`):

- On the edge where `sm_push` is accepted, the FIFO reserves the slot: the write pointer and `rx_level` move then, and `rx_full` is judged on the count at the start of that cycle as above.
- `sm_wdata` carries that push's word during the next cycle, and the FIFO writes it into the reserved slot on the following edge. `sm_wdata` is ignored in every other cycle.
- While the reserved slot is the RX head, `rx_head` shows `sm_wdata` directly, so a host read in that cycle sees the new word.
- A `clear_rx` or RESTART flush in the cycle the word arrives discards it.

Any bench that drives `sm_push` / `sm_wdata` by hand (not through `pio_sm`) must follow this timing: give the word one cycle after its push.
