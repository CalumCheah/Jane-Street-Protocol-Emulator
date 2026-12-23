---
module: sync_2ff
file: src/sync_2ff.v
parent: [host_spi (x3), gpio_fabric (x8)]
build_step: 6
tags: [synchronizer, metastability, cdc, input, bypass]
---
# sync_2ff

Two-flop synchronizer for one asynchronous input bit. Both stages are outputs so `gpio_fabric` can bypass the second stage per pin (SYNC_BYPASS).

## Parameters

| Name | Default | Meaning |
| --- | --- | --- |
| `RESET_VAL` | 1'b0 | Value of both stages in reset: the input's idle level, so leaving reset shows no edge. 0 for pins, SCK and MOSI; 1 for the active-low host CS_n |

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `d` | in | 1 | pad or host pin | Asynchronous input |
| `q1` | out | 1 | gpio_fabric (bypass path) | First stage |
| `q2` | out | 1 | host_spi, gpio_fabric | Second stage, the default synchronized output |

## Notes

- Flops reset to `RESET_VAL`, marked `(* keep *)`, kept adjacent; no logic between stages.
- Reset exception: both flops take `RESET_VAL` asynchronously from `rst_n` (a clear, or a set when `RESET_VAL` is 1). A synchronous reset would put a gate in front of stage 2's D input and cut into the time stage 1 has to settle. `rst_n` comes from `reset_sync`, so its release is already synchronous.
- Latency: an edge at the pad is seen on `q2` after 2 to 3 edges, on `q1` after 1 to 2.
