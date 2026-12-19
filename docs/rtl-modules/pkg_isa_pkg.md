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

Generated from `isa/instructions.json`; never edit by hand. RP2040 PIO 16-bit encoding, IRQ removed. The same run writes `model/isa_legality.py` (the model's legality table, same reserved patterns); `python isa/gen_isa.py --check` fails if either file is out of date.

## Contents

| Item | Definition |
| --- | --- |
| Opcodes `[15:13]` | `OP_JMP`=3'b000, `OP_WAIT`=3'b001, `OP_IN`=3'b010, `OP_OUT`=3'b011, `OP_PUSHPULL`=3'b100, `OP_MOV`=3'b101, `OP_RSVD`=3'b110, `OP_SET`=3'b111 |
| Opcode type | `opcode_e` (the `OP_*` literals above); each operand enum below is typed `<name>_e` |
| Field functions | `f_op(i)`=[15:13], `f_dss(i)`=[12:8], `f_arg(i)`=[7:0], plus one per operand field: `f_jmp_cond`, `f_jmp_addr`, `f_wait_pol`, `f_wait_src`, `f_wait_idx`, `f_in_src`, `f_in_count`, `f_out_dst`, `f_out_count`, `f_pp_is_pull`, `f_pp_if_flag`, `f_pp_block`, `f_pp_zero`, `f_mov_dst`, `f_mov_op`, `f_mov_src`, `f_set_dst`, `f_set_data`. Each takes `logic [15:0]` and returns raw bits |
| Enum literal prefixes | `JMP_`, `WAIT_`, `IN_`, `OUT_`, `MOV_DST_`, `MOV_OP_`, `MOV_SRC_`, `SET_` (e.g. `JMP_X_DEC`, `MOV_SRC_STATUS`) |
| `jmp_cond_e` [7:5] | 000 always, 001 !X, 010 X--, 011 !Y, 100 Y--, 101 X!=Y, 110 PIN, 111 !OSRE |
| `wait_src_e` [6:5] | 00 GPIO, 01 PIN; 10, 11 reserved |
| `in_src_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 NULL, 110 ISR, 111 OSR; 100, 101 reserved |
| `out_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 NULL, 100 PINDIRS, 101 PC, 110 ISR, 111 EXEC |
| `mov_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 PINDIRS, 100 EXEC, 101 PC, 110 ISR, 111 OSR |
| `mov_op_e` [4:3] | 00 none, 01 invert, 10 bit-reverse; 11 reserved |
| `mov_src_e` [2:0] | 000 PINS, 001 X, 010 Y, 011 NULL, 101 STATUS, 110 ISR, 111 OSR; 100 reserved |
| `set_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 100 PINDIRS; others reserved |
| `function automatic logic is_reserved(logic [15:0] i)` | 1 for: opcode 110; WAIT src 10/11; WAIT GPIO idx 8 to 31; IN src 100/101; MOV op 11; MOV src 100; SET dst not in {000,001,010,100}; PUSH/PULL [4:0] != 0 (assumed, pending review) |
