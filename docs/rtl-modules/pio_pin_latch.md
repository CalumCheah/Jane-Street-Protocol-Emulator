---
module: pio_pin_latch
file: src/pio_pin_latch.sv
parent: pio_unit
instance: u_pins
connects_to: [pio_sm, gpio_fabric (via pio_unit)]
build_step: 6
tags: [pins, out latch, dir latch, park, pin_en, side-set precedence]
---
# pio_pin_latch

OUT[7:0] and DIR[7:0] latches. Loads park levels on restart, holds pins outside PIN_EN at their park levels, and lets side-set win over OUT/SET/MOV on the same pin and the same latch (our decision). Next values go to the fabric combinationally so pads change on the commit edge.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `restart_park` | in | 1 (pulse) | pio_sm.restart_park | DIR <- park_en, OUT <- park_val |
| `pin_en` | in | 8 | pio_unit.pin_en | Pins the SM may write |
| `park_en` | in | 8 | pio_unit.park_en | Park drive |
| `park_val` | in | 8 | pio_unit.park_val | Park level |
| `ss_we` | in | 8 | pio_sm.ss_we | Side-set mask |
| `ss_val` | in | 8 | pio_sm.ss_val | Side-set values |
| `ss_dir` | in | 1 | pio_sm.ss_dir | 1 = side-set targets DIR |
| `pw_we` | in | 8 | pio_sm.pw_we | Data write mask |
| `pw_val` | in | 8 | pio_sm.pw_val | Data values |
| `pw_dir` | in | 1 | pio_sm.pw_dir | 1 = data write targets DIR |
| `out_d` | out | 8 | pio_unit.pin_out_d | Next OUT (combinational) |
| `dir_d` | out | 8 | pio_unit.pin_dir_d | Next DIR (combinational) |
| `out_q` | out | 8 | formal, debug | Current OUT |
| `dir_q` | out | 8 | formal, debug | Current DIR |

## Notes

- Reset: OUT and DIR 0 (all released).
- Priority, highest first: reset; `restart_park` (DIR <- park_en, OUT <- park_val for all pins); for a pin outside PIN_EN, its park levels, every cycle (so its program writes are dropped, and a pin added to PIN_EN later starts at its park level rather than a stale value); side-set; OUT/SET/MOV.
- Side-set and data writes to different latches (one DIR, one OUT) on the same pin both apply.
