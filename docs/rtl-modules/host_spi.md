---
module: host_spi
file: src/host_spi.sv
parent: tt_um_pio_engine
instance: u_spi
children: [sync_2ff x3]
connects_to: [register_map, tt_um_pio_engine]
build_step: 7
tags: [host, spi, serial, framing, handshake, miso, burst]
---
# host_spi

Serial side of the host link. SPI mode 0, MSB first, SCK at most clk / 12 (5 MHz at 60 MHz, 4 MHz at the 48 MHz fallback), oversampled by `clk` (SCK is never a clock). Frames a 16-bit header then 16-bit words. Knows bank and address fields but no register meanings. The SCK and MOSI synchronizers reset to 0; the CS_n synchronizer uses `RESET_VAL = 1`, so leaving reset with CS_n idle high shows no edge and starts no frame.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `spi_sck` | in | 1 | top.ui_in[0] | Raw host SCK |
| `spi_mosi` | in | 1 | top.ui_in[1] | Raw host MOSI |
| `spi_cs_n` | in | 1 | top.ui_in[2] | Raw host CS_n (synchronizer RESET_VAL = 1) |
| `spi_miso` | out | 1 | top.uo_out[0] | Registered; low while CS_n is high |
| `req_valid` | out | 1 | register_map.req_valid | Request available |
| `req_ready` | in | 1 | register_map.req_ready | Accepted when valid and ready |
| `req_write` | out | 1 | register_map.req_write | 1 write, 0 read |
| `req_bank` | out | 3 | register_map.req_bank | Header [14:12] |
| `req_addr` | out | 8 | register_map.req_addr | Header [7:0] |
| `req_rsvd` | out | 1 | register_map.req_rsvd | Header [11:8] non-zero |
| `req_wdata` | out | 16 | register_map.req_wdata | Completed 16-bit write transfer |
| `rsp_valid` | in | 1 | register_map.rsp_valid | Response for the outstanding request |
| `rsp_rdata` | in | 16 | register_map.rsp_rdata | Read data |
| `rsp_error` | in | 1 | register_map.rsp_error | Refused; a refused read word shifts out as zeros |
| `rd_commit` | out | 1 (pulse) | register_map.rd_commit | Host clocked the 16th bit of a read transfer, including a refused transfer |
| `partial_error` | out | 1 (pulse) | register_map.partial_error | CS_n rose in the middle of a 16-bit transfer |
| `frame_end` | out | 1 (pulse) | register_map.frame_end | Synchronized CS_n rose and closed the frame for register-level pairing |

## Handshake contract

1. One request outstanding at a time. Every request gets exactly one response within 4 `clk` cycles.
2. A write is requested after its 16th bit. The response reports how the register map handled that transfer. For a 32-bit write the first transfer may only stage the upper half.
3. Read requests look ahead. `rd_commit` marks each fully clocked read transfer and is the point at which the register map advances pairing, applies read side effects, or records a refusal. A speculative response alone has no effect on pairing, FIFO contents, IMEM_ADDR, page-load tracking, or error flags.
4. The register map applies `frame_end` after the final complete write request or `rd_commit` from that frame has taken effect. It then discards any unfinished pair and uncommitted look-ahead. A partial 16-bit transfer raises `partial_error` and generates neither a write request nor a read commit.
5. In a read burst, request the next transfer after the previous commit. Its first bit is due on MISO before the host shows whether it will keep reading, so the last complete transfer can be followed by an unclocked look-ahead. With SCK at clk / 12, half a period is 6 `clk` cycles. The 4-cycle response and the MISO register fit in that interval.

## MISO timing budget

From an SCK falling edge at the pin to the new bit on the MISO pin: 2 to 3 `clk` cycles to see the edge through `sync_2ff`, 1 cycle for the MISO register, then the output pad (about 5 to 10 ns). That must fit in half an SCK period minus the host's MISO setup time. At clk / 12: 6 cycles available (100 ns at 60 MHz, 125 ns at 48 MHz) against at most 4 cycles plus the pad (about 77 ns at 60 MHz, 93 ns at 48 MHz). The host driver picks SCK from the configured clock, never a fixed 5 MHz.

## Frame format

- Header: [15] 1 read / 0 write, [14:12] bank, [11:8] must be 0, [7:0] register.
- A write frame carries the header followed by 16-bit data transfers.
- A read frame carries the header, 16 dummy bits, and then 16-bit data transfers.
- Registers that use 32-bit words carry the upper and lower halves under one CS assertion. A frame can contain multiple complete words. See the [register map](register_map.md#32-bit-data-transfers).
- MISO shifts on SCK falling edges; MOSI is sampled on detected SCK rising edges.
