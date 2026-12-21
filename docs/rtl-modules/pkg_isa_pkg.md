---
module: isa_pkg
kind: package
file: src/isa_pkg.sv
generated_from: isa/instructions.json (by isa/gen_isa.py)
used_by: [pio_decode, pio_sm]
build_step: 2
tags: [isa, encoding, opcode, reserved, legality]
---
# isa_pkg (generated package)

Generated from `isa/instructions.json`; never edit by hand. 32-bit words (ISA v4): XT half [31:16] plus the RP2350 PIO 16-bit core [15:0] (pioasm `.pio_version 1`), IRQ removed, opcode 110 reused as EXT. Full definition: `docs/isa.md`.

## Contents

| Item | Definition |
| --- | --- |
| XT fields | `f_opx(i)`=[31:24] (SET literal high bits; reserved on JMP/WAIT), `f_pg(i)`=[23:20] (JMP page offset), `f_dlyhi(i)`=[19:16] (delay high bits) |
| Opcodes `[15:13]` | `OP_JMP`=3'b000, `OP_WAIT`=3'b001, `OP_IN`=3'b010, `OP_OUT`=3'b011, `OP_PUSHPULL`=3'b100, `OP_MOV`=3'b101, `OP_EXT`=3'b110, `OP_SET`=3'b111 |
| Field functions | `f_op(i)`=[15:13], `f_dss(i)`=[12:8], `f_arg(i)`=[7:0], plus one per operand field: `f_jmp_cond`, `f_jmp_addr`, `f_wait_pol`, `f_wait_src`, `f_wait_idx`, `f_in_src`, `f_in_count`, `f_out_dst`, `f_out_count`, `f_pp_is_pull`, `f_pp_if_flag`, `f_pp_block`, `f_pp_zero`, `f_mov_dst`, `f_mov_op`, `f_mov_src`, `f_ext_sub`, `f_ext_bsrc`, `f_ext_dir` [2], `f_ext_crc_zero` [1:0], `f_ext_args` [4:0], `f_set_dst`, `f_set_data`. Each takes `logic [31:0]` and returns raw bits |
| Type names and literal prefixes | `opcode_e`; each enum below is typed `<name>_e`. Prefixes: `JMP_`, `WAIT_`, `IN_`, `OUT_`, `MOV_DST_`, `MOV_OP_`, `MOV_SRC_`, `EXT_`, `BSRC_` (`BSRC_OSR_LSB`, `BSRC_OSR_MSB`, `BSRC_ISR_MSB`, `BSRC_ISR_LSB`), `SET_` |
| Model table | The same run writes `model/isa_legality.py` with the same reserved patterns; `python isa/gen_isa.py --check` fails if either file is out of date |
| `jmp_cond_e` [7:5] | 000 always, 001 !X, 010 X--, 011 !Y, 100 Y--, 101 X!=Y, 110 PIN, 111 !OSRE |
| `wait_src_e` [6:5] | 00 GPIO, 01 PIN, 11 JMPPIN (JMP_PIN + idx[1:0]); 10 reserved |
| `in_src_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 NULL, 110 ISR, 111 OSR; 100, 101 reserved |
| `out_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 NULL, 100 PINDIRS, 101 PC, 110 ISR, 111 EXEC |
| `mov_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 PINDIRS, 100 EXEC, 101 PC, 110 ISR, 111 OSR |
| `mov_op_e` [4:3] | 00 none, 01 invert, 10 bit-reverse; 11 reserved |
| `mov_src_e` [2:0] | 000 PINS, 001 X, 010 Y, 011 NULL, 101 STATUS, 110 ISR, 111 OSR; 100 reserved |
| `ext_sub_e` [7:5] | 000 CRC, 001 CRCLD, 010 CRCRD, 011 FITRIG; 100 to 111 reserved |
| `crc_bsrc_e` [4:3] | 00 OSR[0], 01 OSR[31], 10 ISR[31], 11 ISR[0]; [2] dir: 0 reflected, 1 normal |
| `set_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 100 PINDIRS; others reserved |
| `function automatic logic is_reserved(logic [31:0] i)` | 1 for: PG != 0 on a non-JMP; OPX != 0 on a non-SET; EXT sub-op 100 to 111, EXT CRC with [1:0] != 0, CRCLD/CRCRD/FITRIG with [4:0] != 0; WAIT src 10; WAIT JMPPIN with idx[4:2] != 0; WAIT GPIO idx 8 to 31; IN src 100/101; MOV op 11; MOV src 100; SET dst not in {000,001,010,100}; PUSH/PULL [4:0] != 0 (includes RP2350 RX-FIFO random access) |
