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
| `req_wdata` | out | 16 | register_map.req_wdata | Write word (complete) |
| `rsp_valid` | in | 1 | register_map.rsp_valid | Response for the outstanding request |
| `rsp_rdata` | in | 16 | register_map.rsp_rdata | Read data |
| `rsp_error` | in | 1 | register_map.rsp_error | Refused; a refused read word shifts out as zeros |
| `rd_commit` | out | 1 (pulse) | register_map.rd_commit | Host clocked the 16th bit of a read word, refused or not |
| `partial_error` | out | 1 (pulse) | register_map.partial_error | CS_n rose in the middle of a 16-bit word (not between words: pairs of words are the host's responsibility) |

## Handshake contract (from the old plan, Section 8)

1. One request outstanding at a time. Every request gets exactly one response within 4 `clk` cycles.
2. A write is requested only after its 16th bit, so it is complete. The response reports refusal.
3. A read request only looks; it changes nothing until `rd_commit`, not even when it is refused. IMEM_DATA is readable while the SM is stopped (two 16-bit transfers per 32-bit word, [31:16] first); a committed IMEM_DATA read ends any load in progress, and the address advances on the commit of the second half.
4. `rd_commit` makes a read final (RX pop, half-word advance), or, for a refused read, records the refusal (HOST_ERR, and RXUNDER for an empty RXF). Sent when the host clocks the 16th bit of a read word, whether it was refused or not.
5. If CS_n rises early, `partial_error` instead, and the read has no effect.
6. In a burst, the next read is requested after the commit. This is a look-ahead: the next word's first bit is due on MISO before the host shows whether it will keep reading, so the last word of every read frame requests one more word that the host never clocks. Because refusals are recorded only at commit, that look-ahead leaves no trace (an RXF burst that empties the FIFO sets no HOST_ERR). With SCK at clk / 12, half an SCK period is 6 `clk` cycles, so the next word's first bit is due on MISO 6 cycles after the commit; the 4-cycle response plus the MISO register fits. A faster SCK breaks this contract.

## MISO timing budget

From an SCK falling edge at the pin to the new bit on the MISO pin: 2 to 3 `clk` cycles to see the edge through `sync_2ff`, 1 cycle for the MISO register, then the output pad (about 5 to 10 ns). That must fit in half an SCK period minus the host's MISO setup time. At clk / 12: 6 cycles available (100 ns at 60 MHz, 125 ns at 48 MHz) against at most 4 cycles plus the pad (about 77 ns at 60 MHz, 93 ns at 48 MHz). The host driver picks SCK from the configured clock, never a fixed 5 MHz.

## Frame format

- Header: [15] 1 read / 0 write, [14:12] bank, [11:8] must be 0, [7:0] register.
- Write: header, then one or more 16-bit words; each takes effect at its 16th bit.
- Read: header, 16 dummy bits, then one or more 16-bit words.
- MISO shifts on SCK falling edges; MOSI is sampled on detected SCK rising edges.
