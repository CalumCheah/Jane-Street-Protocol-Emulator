---
module: pio_unit
file: src/pio_unit.sv
parent: tt_um_pio_engine
instance: u_sm0
children: [pio_clkdiv, pio_sm, pio_fifo_pair, pio_pin_latch]
connects_to: [register_map, profile_regs, pio_imem, gpio_fabric, fault_injector, tt_um_pio_engine]
build_step: 5
tags: [state machine wrapper, sm, growth, second sm]
---
# pio_unit

One complete state machine: divider, core, FIFOs, pin latches. No logic of its own; it passes `pio_sm.fetch_addr` (the next PC) to the synchronous IMEM. A second SM (last growth item) is a second instance plus a merge in `gpio_fabric`.

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `FIFO_DEPTH` | 4 | Per direction; joined depth is 2x |

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `cfg` | in | profile_t | profile_regs.act_cfg | Active profile |
| `pin_en` | in | 8 | register_map.pin_en | Pins the SM may write |
| `park_en` | in | 8 | register_map.park_en | Park drive |
| `park_val` | in | 8 | register_map.park_val | Park level |
| `enable` | in | 1 | register_map.sm_enable | CTRL.ENABLE |
| `restart_pulse` | in | 1 | register_map.sm_restart_pulse | CTRL.RESTART |
| `clear_fault_pulse` | in | 1 | register_map.sm_clear_fault_pulse | CLEAR[0] |
| `exec_pulse` | in | 1 | register_map.sm_exec_pulse | Host INSTR |
| `exec_instr` | in | 32 | register_map.sm_exec_instr | Host INSTR word |
| `imem_addr` | out | 9 | pio_imem.sm_addr | pio_sm.fetch_addr |
| `imem_data` | in | 32 | pio_imem.sm_rdata | Fetched word |
| `pins_in` | in | 8 | gpio_fabric.pins_in | Synchronized pins |
| `txf_push` | in | 1 | register_map.txf_push | Host TX write |
| `txf_wdata` | in | 32 | register_map.txf_wdata | Host TX word |
| `txf_full` | out | 1 | register_map.txf_full, top.uo_out[3] | TX full |
| `rxf_pop` | in | 1 | register_map.rxf_pop | Host RX read committed |
| `rxf_rdata` | out | 32 | register_map.rxf_rdata | RX head |
| `rxf_empty` | out | 1 | register_map.rxf_empty, top.uo_out[2] | RX empty |
| `tx_level` | out | 4 | register_map.tx_level | TX entries |
| `rx_level` | out | 4 | register_map.rx_level | RX entries |
| `fifo_clear_tx` | in | 1 | register_map.fifo_clear_tx | Empty TX |
| `fifo_clear_rx` | in | 1 | register_map.fifo_clear_rx | Empty RX |
| `state` | out | 2 | register_map.sm_state, top | sm_state_e |
| `running` | out | 1 | fault_injector.sm_running, gpio_fabric.sm_running, top.uo_out[5] | state == RUNNING (registered) |
| `stalled` | out | 1 | register_map.sm_stalled | Last SM cycle stalled |
| `idle` | out | 1 | register_map.sm_idle, top.uo_out[4] | Stalled on PULL/autopull with TX empty |
| `pc` | out | 9 | register_map.sm_pc | Program counter |
| `evt_txstall` | out | 1 (pulse) | register_map.evt_txstall | FDEBUG event |
| `evt_rxstall` | out | 1 (pulse) | register_map.evt_rxstall | FDEBUG event |
| `fi_trig_pulse` | out | 1 (pulse) | fault_injector.ext_trig_pulse | EXT FITRIG event (from pio_sm) |
| `pin_out_d` | out | 8 | gpio_fabric.out_d | Next OUT latch |
| `pin_dir_d` | out | 8 | gpio_fabric.dir_d | Next DIR latch |
