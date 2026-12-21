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

Serial side of the host link. SPI mode 0, MSB first, SCK at most 5 MHz, oversampled by `clk` (SCK is never a clock). Frames a 16-bit header then 16-bit words. Knows bank and address fields but no register meanings.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `spi_sck` | in | 1 | top.ui_in[0] | Raw host SCK |
| `spi_mosi` | in | 1 | top.ui_in[1] | Raw host MOSI |
| `spi_cs_n` | in | 1 | top.ui_in[2] | Raw host CS_n |
| `spi_miso` | out | 1 | top.uo_out[0] | Registered; low while CS_n is high |
| `req_valid` | out | 1 | register_map.req_valid | Request available |
| `req_ready` | in | 1 | register_map.req_ready | Accepted when valid and ready |
| `req_write` | out | 1 | register_map.req_write | 1 write, 0 read |
| `req_bank` | out | 3 | register_map.req_bank | Header [14:12] |
| `req_addr` | out | 8 | register_map.req_addr | Header [7:0] |
| `req_rsvd` | out | 1 | register_map.req_rsvd | Header [11:8] non-zero |
| `req_wdata` | out | 16 | register_map.req_wdata | Write word (complete) |
| `rsp_valid` | in | 1 | register_map.rsp_valid | Response for the outstanding request |
| `rsp_rdata` | in | 16 | register_map.rsp_rdata | Read data |
| `rsp_error` | in | 1 | register_map.rsp_error | Refused; a refused read is never committed |
| `rd_commit` | out | 1 (pulse) | register_map.rd_commit | Host clocked the 16th bit of a read word |
| `partial_error` | out | 1 (pulse) | register_map.partial_error | CS_n rose mid-word |

## Handshake contract (from the old plan, Section 8)

1. One request outstanding at a time. Every request gets exactly one response within 4 `clk` cycles.
2. A write is requested only after its 16th bit, so it is complete. The response reports refusal.
3. A read request only looks; it changes nothing until `rd_commit`. IMEM_DATA is readable while the SM is stopped (two 16-bit transfers per 32-bit word, [31:16] first); a committed IMEM_DATA read ends any load in progress, and the address advances on the commit of the second half.
4. `rd_commit` makes a read final (RX pop, half-word advance). Sent when the host clocks the 16th bit.
5. If CS_n rises early, `partial_error` instead, and the read has no effect.
6. In a burst, the next read is requested after the commit. At 60 MHz and 5 MHz SCK the next word's first bit is due 6 cycles later.

## Frame format

- Header: [15] 1 read / 0 write, [14:12] bank, [11:8] must be 0, [7:0] register.
- Write: header, then one or more 16-bit words; each takes effect at its 16th bit.
- Read: header, 16 dummy bits, then one or more 16-bit words.
- MISO shifts on SCK falling edges; MOSI is sampled on detected SCK rising edges.
