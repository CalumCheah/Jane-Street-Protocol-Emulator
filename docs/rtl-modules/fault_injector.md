---
module: fault_injector
file: src/fault_injector.sv
parent: tt_um_pio_engine
instance: u_fi
connects_to: [register_map, gpio_fabric, pio_unit, tt_um_pio_engine]
build_step: 8
tags: [fault injection, glitch, trigger, arm, delay, width, unique feature]
---
# fault_injector

Ported from the old plan, Section 6, with "owner" read as "the SM, if the pin is in PIN_EN". When armed it counts COUNT trigger events (only while the SM runs): edges on the trigger pin, or EXT FITRIG pulses when `cfg.trig_src` is 1, waits DELAY cycles, then raises `active` for WIDTH cycles, then stops until re-armed. It never drives a pin; `gpio_fabric` applies the mode. Arm refusals are checked in `register_map`, so `arm_pulse` is always legal here.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `cfg` | in | fi_cfg_t | register_map.fi_cfg | Uses trig_src, trigger, edge_rising, count, delay, width |
| `ext_trig_pulse` | in | 1 (pulse) | pio_unit.fi_trig_pulse | FITRIG event; counted instead of pin edges when `cfg.trig_src` = 1. Registered here before it is counted |
| `arm_pulse` | in | 1 | register_map.fi_arm_pulse | Arm |
| `cancel_pulse` | in | 1 | register_map.fi_cancel_pulse | Cancel (wins over arm) |
| `pins_in` | in | 8 | gpio_fabric.pins_in | Synchronized pins; our own and external edges both count |
| `sm_running` | in | 1 | pio_unit.running | Edges count only while RUNNING; leaving RUNNING aborts to idle |
| `active_d` | out | 1 | gpio_fabric.fi_active_d | Disturbance next cycle (pad register path) |
| `active_q` | out | 1 | top.uo_out[7] | Disturbance now, aligned with pads |
| `state` | out | 2 | register_map.fi_state | 0 idle, 1 armed, 2 waiting or active, 3 done |
| `busy` | out | 1 | register_map.fi_busy | Armed, waiting or active |

## Notes

- Disturbance starts DELAY + 3 cycles after one of our own edges; 2 to 3 (rarely 4) after an external edge. In cycles: with T the cycle in which the COUNT-th event is seen, `active_d` is high for T + DELAY to T + DELAY + WIDTH - 1.
- Arming while the SM is stopped is allowed: the injector stays armed and counts once the SM runs. Only a RUNNING -> not RUNNING change aborts (armed, waiting or active go to idle).
- FITRIG latency, which the model follows: `ext_trig_pulse` is high in the SM cycle that commits the FITRIG and comes straight from decode of the SRAM word, so the injector registers it first and counts the registered pulse. The disturbance therefore reaches the pads DELAY + 1 system cycles after the FITRIG's commit edge (the edge where the FITRIG's own side-set and pin writes land). Registering keeps FITRIG off the SRAM-to-pad critical path.
