---
module: profile_regs
file: src/profile_regs.sv
parent: tt_um_pio_engine
instance: u_prof
connects_to: [register_map, pio_unit]
build_step: 6
tags: [profile, configuration, clkdiv, execctrl, shiftctrl, pinctrl, active profile]
---
# profile_regs

Four stored configuration profiles, written field by field by the host, plus the 4:1 mux that presents the active profile. Applies no refusal rules; `register_map` decides whether a write happens. Reset values follow `pio_pkg::profile_reset()`.

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `N_PROFILES` | 4 | Profile banks |

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `we` | in | 1 | register_map.prof_we | Field write |
| `wsel` | in | 2 | register_map.prof_wsel | Profile number |
| `waddr` | in | 4 | register_map.prof_waddr | Register address 2 to C (see register_map.md) |
| `wdata` | in | 16 | register_map.prof_wdata | Data |
| `rsel` | in | 2 | register_map.prof_rsel | Readback profile |
| `raddr` | in | 4 | register_map.prof_raddr | Readback address |
| `rdata` | out | 16 | register_map.prof_rdata | Readback data, combinational |
| `active_sel` | in | 2 | register_map.active_prof | Active profile |
| `act_cfg` | out | profile_t | pio_unit.cfg, register_map.act_cfg | Active profile contents |
| `pages_of` | out | 64 | register_map.prof_pages | PAGES of profile i at [16i+15:16i] |
| `entry_pc_of` | out | 36 | register_map.prof_entry_pcs | ENTRY_PC of profile i at [9i+8:9i], for the ENABLE check |

## Notes

- Address 0C is IDLE_PC; EXECCTRL2[7] writes `exec.host16`. Values are range-checked in `register_map`, never here.

- Timing fallback: if the `act_cfg` mux appears in the PC-to-pad path, add a shadow copy loaded on RESTART.
