---
module: gpio_fabric
file: src/gpio_fabric.sv
parent: tt_um_pio_engine
instance: u_fab
children: [sync_2ff x8]
connects_to: [pio_unit, fault_injector, register_map, tt_um_pio_engine]
build_step: 6
tags: [pins, pads, open-drain, park, safety, injector, synchronizer, uio, critical path]
---
# gpio_fabric

The only module that drives `uio`. Per pin, each stage can only restrict or modify the previous one: (1) pin enable, (2) open-drain map, (3) fault injector, (4) park and state gating, (5) one pad register. Inputs return through `sync_2ff` with a per-pin bypass of the second stage.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `out_d` | in | 8 | pio_unit.pin_out_d | Next OUT latch |
| `dir_d` | in | 8 | pio_unit.pin_dir_d | Next DIR latch |
| `sm_running` | in | 1 | pio_unit.running | Registered; low -> enabled pins show park levels |
| `pin_en` | in | 8 | register_map.pin_en | Pins the SM may drive |
| `od_mask` | in | 8 | register_map.od_mask | Open-drain pins |
| `sync_bypass` | in | 8 | register_map.sync_bypass | Use first sync stage |
| `park_en` | in | 8 | register_map.park_en | Park drive |
| `park_val` | in | 8 | register_map.park_val | Park level |
| `fi_active_d` | in | 1 | fault_injector.active_d | Disturbance next cycle |
| `fi_target` | in | 3 | register_map.fi_cfg.target | Target pin |
| `fi_mode` | in | 2 | register_map.fi_cfg.mode | 0 low, 1 high, 2 release, 3 invert |
| `ena` | in | 1 | top.ena | Low forces all `uio_oe` to 0 |
| `uio_in` | in | 8 | top.uio_in | Raw pad inputs |
| `uio_out` | out | 8 | top.uio_out | Pad register value |
| `uio_oe` | out | 8 | top.uio_oe | Pad register enable, gated by `ena` |
| `pins_in` | out | 8 | pio_unit.pins_in, fault_injector.pins_in | `sync_bypass[i] ? q1 : q2` |

## Per-pin rules

| Stage | Rule |
| --- | --- |
| 1 Pin enable | oe = dir_d & pin_en; val = out_d |
| 2 Open-drain | if od: oe = oe & !val, val = 0 (never driven high) |
| 3 Injector (target pin, active) | mode 0: drive 0; 1: drive 1 (open-drain: release); 2: release; 3: invert (released stays released; open-drain: low <-> released). Modes 0 and 1 drive the pin even if the SM left it an input, but only if it is in PIN_EN. For invert, an open-drain pin the SM drives (DIR set) is pulled low when the SM asked for 1 and released when it asked for 0 |
| 4 Park / state | if !sm_running: oe = pin_en & park_en (open-drain with park_val 1: release), val = park_val (open-drain: 0) |
| 5 Pad register | pad_oe_q, pad_out_q reset to released; uio_oe = pad_oe_q & ena |

## Notes

- Timing fallback: if the PC-to-pad path misses 60 MHz, add a register between stage 4 and the pad register. All outputs then move one cycle later together.
- Formal: no open-drain pin ever driven high; no pin outside PIN_EN ever driven; not running implies park levels. The pad register lags its inputs by one cycle, so state the PIN_EN and open-drain properties against the values registered with the pad (`pin_en` and `od_mask` delayed one cycle), not against the current register values: a PIN_EN write is seen at the pads one cycle later.
- SYNC_BYPASS is only for inputs that change in step with our own outputs (for example SPI MISO clocked by our SCK). On an asynchronous input, a first stage that has not settled feeds many flops at once (WAIT and JMP PIN, the stall and next-PC logic, the injector's edge detector), which can leave the SM in a state no single input value explains, not just a sample one cycle early. Document this for users of PINCFG.
