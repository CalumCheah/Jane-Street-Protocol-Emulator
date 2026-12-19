---
module: pio_decode
file: src/pio_decode.sv
parent: pio_sm
instance: u_dec
connects_to: [pio_sm]
build_step: 5.3, 5.7
tags: [decode, combinational, side-set, delay, reserved, legality]
---
# pio_decode

Pure combinational decode of one 16-bit word. Splits the delay/side-set field [12:8] using the active profile and flags reserved encodings with `isa_pkg::is_reserved`. Separate so reserved-word tests can run on decode alone.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `instr` | in | 16 | pio_sm (selected word) | Word to decode |
| `sideset_count` | in | 3 | cfg.pins.sideset_count | 0 to 5, includes enable bit when side_en |
| `side_en` | in | 1 | cfg.exec.side_en | Bit 12 is the per-instruction side-set enable |
| `dec` | out | dec_t | pio_sm | Decoded fields (see pkg_pio_pkg.md) |

## Side-set split

- The top `sideset_count` bits of [12:8] are side-set; the remaining low bits are delay.
- With `side_en`, bit 12 is the enable: `ss_valid` = bit 12, `ss_width` = sideset_count - 1, data = the next bits down.
- Without `side_en`: `ss_valid` = (sideset_count != 0), `ss_width` = sideset_count.
