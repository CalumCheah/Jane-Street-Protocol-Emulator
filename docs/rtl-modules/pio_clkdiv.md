---
module: pio_clkdiv
file: src/pio_clkdiv.sv
parent: pio_unit
instance: u_div
connects_to: [pio_sm]
build_step: 5.1
tags: [clock divider, fractional, 16.8, clock enable, baud]
---
# pio_clkdiv

16.8 fractional clock divider producing the SM clock enable. Same formula as the Pico SDK. Cleared on RESTART, so `sm_en` is high on the first RUNNING cycle after RESTART and the first instruction runs on the system cycle after the CTRL write takes effect.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `run` | in | 1 | pio_sm.running | Count only while RUNNING |
| `restart_pulse` | in | 1 | pio_unit.restart_pulse | Clear counter and accumulator |
| `div_int` | in | 16 | cfg.clkdiv_int | 0 means 65,536 |
| `div_frac` | in | 8 | cfg.clkdiv_frac | Fraction /256 |
| `sm_en` | out | 1 | pio_sm.sm_en | One SM cycle; high every cycle when INT 1, FRAC 0 |

## Notes

- With FRAC != 0, consecutive SM cycles differ by at most one system cycle.
- Phase, which the model must match: each `sm_en` adds FRAC to an 8-bit accumulator cleared on RESTART, and a carry makes the next period INT + 1. The k-th `sm_en` after the first therefore comes k x INT + floor(k x FRAC / 256) cycles after it (INT = 0 counts as 65,536). This is our definition; it is not tied to any RP2350 trace.
- The counter counts down from a value loaded at each `sm_en`. While `run` is low the divider holds, so ENABLE without RESTART continues the current period. A CLKDIV written while stopped takes effect at the next SM cycle boundary: the current period finishes at the value it was loaded with.
- `sm_en` is the only thing the divider drives. It sets how many system cycles one SM cycle lasts; everything else (host link, FIFO host side, fabric, injector) runs every `clk` cycle.
