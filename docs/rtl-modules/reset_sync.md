---
module: reset_sync
file: src/reset_sync.v
parent: tt_um_pio_engine
instance: u_rst
connects_to: [tt_um_pio_engine]
build_step: 1
tags: [reset, synchronizer, async assert, sync release]
---
# reset_sync

Turns the external `rst_n` into the design reset: asynchronous assert, synchronous release, so every flop leaves reset on the same clock edge. Has `clk` but no `rst_n` port (its reset is `rst_n_in`).

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `clk` | in | 1 | top.clk | System clock |
| `rst_n_in` | in | 1 | top.rst_n | Raw Tiny Tapeout reset, asynchronous |
| `rst_n_out` | out | 1 | every module's `rst_n` | Synchronized reset |

## Notes

- Two flops with asynchronous clear from `rst_n_in`, D of the first tied to 1. Mark `(* keep *)`.
- `rst_n_out` asserts immediately when `rst_n_in` falls and releases two `clk` edges after `rst_n_in` rises.
