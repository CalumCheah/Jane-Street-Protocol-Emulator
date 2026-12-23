---
module: isa_pkg
kind: package
file: src/isa_pkg.sv
generated_from: isa/instructions.json (by isa/gen_isa.py)
used_by: [pio_sm]
build_step: 2
tags: [isa, encoding, opcode, reserved, legality]
---
# isa_pkg (generated package)

Generated from `isa/instructions.json`; never edit by hand. 32-bit words (ISA v4): XT half [31:16] plus a 16-bit core [15:0] that borrows the RP2350 PIO encoding (pioasm `.pio_version 1`), with IRQ, OUT EXEC and MOV EXEC removed and opcode 110 reused as EXT. Full definition: `docs/isa.md`.

## Contents

| Item | Definition |
| --- | --- |
| XT fields | `f_opx(i)`=[31:24] (SET literal high bits; reserved on JMP/WAIT), `f_pg(i)`=[23:20] (JMP page offset), `f_dlyhi(i)`=[19:16] (delay high bits) |
| Opcodes `[15:13]` | `OP_JMP`=3'b000, `OP_WAIT`=3'b001, `OP_IN`=3'b010, `OP_OUT`=3'b011, `OP_PUSHPULL`=3'b100, `OP_MOV`=3'b101, `OP_EXT`=3'b110, `OP_SET`=3'b111 |
| Field functions | `f_op(i)`=[15:13], `f_dss(i)`=[12:8], `f_arg(i)`=[7:0], plus one per operand field. For `is_reserved` and tests; `pio_sm` slices the word directly |
| `jmp_cond_e` [7:5] | 000 always, 001 !X, 010 X--, 011 !Y, 100 Y--, 101 X!=Y, 110 PIN, 111 !OSRE |
| `wait_src_e` [6:5] | 00 GPIO (idx 0 to 7), 01 PIN (idx 0 to 7), 11 JMPPIN (JMP_PIN + idx[1:0]); 10 reserved |
| `in_src_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 NULL, 110 ISR, 111 OSR; 100, 101 reserved |
| `out_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 NULL, 100 PINDIRS, 101 PC, 110 ISR; 111 reserved (was EXEC) |
| `mov_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 011 PINDIRS, 101 PC, 110 ISR, 111 OSR; 100 reserved (was EXEC) |
| `mov_op_e` [4:3] | 00 none, 01 invert, 10 bit-reverse; 11 reserved |
| `mov_src_e` [2:0] | 000 PINS, 001 X, 010 Y, 011 NULL, 101 STATUS, 110 ISR, 111 OSR; 100 reserved |
| `ext_sub_e` [7:5] | 000 CRC, 001 CRCLD, 010 CRCRD, 011 FITRIG; 100 to 111 reserved |
| `crc_bsrc_e` [4:3] | 00 OSR_LSB, 01 OSR_MSB (the bit the next OUT shifts, looking through autopull), 10 IN_LAST (last bit IN shifted in); 11 reserved; [2] dir: 0 reflected, 1 normal |
| `set_dst_e` [7:5] | 000 PINS, 001 X, 010 Y, 100 PINDIRS; others reserved |
| `function automatic logic is_reserved(logic [31:0] i)` | 1 for: PG != 0 on a non-JMP; OPX != 0 on a non-SET; EXT sub-op 100 to 111, EXT CRC with [1:0] != 0 or bit source 11, CRCLD/CRCRD/FITRIG with [4:0] != 0; WAIT src 10; WAIT JMPPIN with idx[4:2] != 0; WAIT GPIO or PIN idx 8 to 31; IN src 100/101; OUT dst 111; MOV dst 100; MOV op 11; MOV src 100; SET dst not in {000,001,010,100}; PUSH/PULL [4:0] != 0 (includes RP2350 RX-FIFO random access). The page guard is not here: it depends on PC and PAGES, so it lives in `pio_sm` |
