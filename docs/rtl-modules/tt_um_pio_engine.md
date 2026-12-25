---
module: tt_um_pio_engine
file: src/project.v
parent: none (Tiny Tapeout top)
children: [reset_sync, host_spi, register_map, profile_regs, pio_imem, pio_unit, fault_injector, gpio_fabric]
build_step: 1 (template), 7 (full wiring)
tags: [top, tiny tapeout, pinout, uo_out, wiring]
---
# tt_um_pio_engine

Tiny Tapeout top level. Wiring and the `uo_out` assignment only; no flops of its own. Port list is fixed by Tiny Tapeout.

The top routes `u_spi.frame_end` to `u_regs.frame_end` alongside the request, response, `rd_commit`, and `partial_error` signals.

## Ports

| Port | Dir | Width | Description |
| --- | --- | --- | --- |
| `ui_in` | in | 8 | [0] host SCK, [1] host MOSI, [2] host CS_n, [7:3] unused |
| `uo_out` | out | 8 | See uo_out map below |
| `uio_in` | in | 8 | Protocol pin inputs -> `gpio_fabric.uio_in` |
| `uio_out` | out | 8 | <- `gpio_fabric.uio_out` |
| `uio_oe` | out | 8 | <- `gpio_fabric.uio_oe` (already gated by `ena`) |
| `ena` | in | 1 | Design selected -> `gpio_fabric.ena` |
| `clk` | in | 1 | System clock, 60 MHz |
| `rst_n` | in | 1 | Raw reset -> `reset_sync.rst_n_in` |

## uo_out map

| Bit | Signal | Source |
| --- | --- | --- |
| 0 | MISO | `host_spi.spi_miso` |
| 1 | IRQ | `register_map.irq` |
| 2 | RX FIFO not empty | `!pio_unit.rxf_empty` |
| 3 | TX FIFO not full | `!pio_unit.txf_full` |
| 4 | IDLE | `pio_unit.idle` |
| 5 | RUNNING | `pio_unit.running` |
| 6 | FAULTED | `pio_unit.state == SM_FAULTED` |
| 7 | Injector active | `fault_injector.active_q` |
