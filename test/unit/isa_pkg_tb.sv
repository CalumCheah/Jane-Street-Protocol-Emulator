// Test wrapper for isa_pkg: exposes every field function and is_reserved as
// combinational outputs, and every enum literal as a named probe wire.
// Uses explicit isa_pkg:: references (Yosys 0.33 does not accept import).

`default_nettype none

module isa_pkg_tb (
    input  logic [31:0] instr,
    output logic        reserved,
    // common fields
    output logic [7:0]  opx,
    output logic [3:0]  pg,
    output logic [3:0]  dlyhi,
    output logic [2:0]  op,
    output logic [4:0]  dss,
    output logic [7:0]  arg,
    // operand fields
    output logic [2:0]  jmp_cond,
    output logic [4:0]  jmp_addr,
    output logic        wait_pol,
    output logic [1:0]  wait_src,
    output logic [4:0]  wait_idx,
    output logic [2:0]  in_src,
    output logic [4:0]  in_count,
    output logic [2:0]  out_dst,
    output logic [4:0]  out_count,
    output logic        pp_is_pull,
    output logic        pp_if_flag,
    output logic        pp_block,
    output logic [4:0]  pp_zero,
    output logic [2:0]  mov_dst,
    output logic [1:0]  mov_op,
    output logic [2:0]  mov_src,
    output logic [2:0]  ext_sub,
    output logic [1:0]  ext_bsrc,
    output logic        ext_dir,
    output logic [1:0]  ext_crc_zero,
    output logic [4:0]  ext_args,
    output logic [2:0]  set_dst,
    output logic [4:0]  set_data
);

  assign reserved     = isa_pkg::is_reserved(instr);
  assign opx          = isa_pkg::f_opx(instr);
  assign pg           = isa_pkg::f_pg(instr);
  assign dlyhi        = isa_pkg::f_dlyhi(instr);
  assign op           = isa_pkg::f_op(instr);
  assign dss          = isa_pkg::f_dss(instr);
  assign arg          = isa_pkg::f_arg(instr);
  assign jmp_cond     = isa_pkg::f_jmp_cond(instr);
  assign jmp_addr     = isa_pkg::f_jmp_addr(instr);
  assign wait_pol     = isa_pkg::f_wait_pol(instr);
  assign wait_src     = isa_pkg::f_wait_src(instr);
  assign wait_idx     = isa_pkg::f_wait_idx(instr);
  assign in_src       = isa_pkg::f_in_src(instr);
  assign in_count     = isa_pkg::f_in_count(instr);
  assign out_dst      = isa_pkg::f_out_dst(instr);
  assign out_count    = isa_pkg::f_out_count(instr);
  assign pp_is_pull   = isa_pkg::f_pp_is_pull(instr);
  assign pp_if_flag   = isa_pkg::f_pp_if_flag(instr);
  assign pp_block     = isa_pkg::f_pp_block(instr);
  assign pp_zero      = isa_pkg::f_pp_zero(instr);
  assign mov_dst      = isa_pkg::f_mov_dst(instr);
  assign mov_op       = isa_pkg::f_mov_op(instr);
  assign mov_src      = isa_pkg::f_mov_src(instr);
  assign ext_sub      = isa_pkg::f_ext_sub(instr);
  assign ext_bsrc     = isa_pkg::f_ext_bsrc(instr);
  assign ext_dir      = isa_pkg::f_ext_dir(instr);
  assign ext_crc_zero = isa_pkg::f_ext_crc_zero(instr);
  assign ext_args     = isa_pkg::f_ext_args(instr);
  assign set_dst      = isa_pkg::f_set_dst(instr);
  assign set_data     = isa_pkg::f_set_data(instr);

  // ---- Literal probes: k_<LITERAL> carries the literal's value ----
  (* keep *) wire [2:0] k_OP_JMP      = isa_pkg::OP_JMP;
  (* keep *) wire [2:0] k_OP_WAIT     = isa_pkg::OP_WAIT;
  (* keep *) wire [2:0] k_OP_IN       = isa_pkg::OP_IN;
  (* keep *) wire [2:0] k_OP_OUT      = isa_pkg::OP_OUT;
  (* keep *) wire [2:0] k_OP_PUSHPULL = isa_pkg::OP_PUSHPULL;
  (* keep *) wire [2:0] k_OP_MOV      = isa_pkg::OP_MOV;
  (* keep *) wire [2:0] k_OP_EXT      = isa_pkg::OP_EXT;
  (* keep *) wire [2:0] k_OP_SET      = isa_pkg::OP_SET;

  (* keep *) wire [2:0] k_JMP_ALWAYS   = isa_pkg::JMP_ALWAYS;
  (* keep *) wire [2:0] k_JMP_NOT_X    = isa_pkg::JMP_NOT_X;
  (* keep *) wire [2:0] k_JMP_X_DEC    = isa_pkg::JMP_X_DEC;
  (* keep *) wire [2:0] k_JMP_NOT_Y    = isa_pkg::JMP_NOT_Y;
  (* keep *) wire [2:0] k_JMP_Y_DEC    = isa_pkg::JMP_Y_DEC;
  (* keep *) wire [2:0] k_JMP_X_NE_Y   = isa_pkg::JMP_X_NE_Y;
  (* keep *) wire [2:0] k_JMP_PIN      = isa_pkg::JMP_PIN;
  (* keep *) wire [2:0] k_JMP_NOT_OSRE = isa_pkg::JMP_NOT_OSRE;

  (* keep *) wire [1:0] k_WAIT_GPIO   = isa_pkg::WAIT_GPIO;
  (* keep *) wire [1:0] k_WAIT_PIN    = isa_pkg::WAIT_PIN;
  (* keep *) wire [1:0] k_WAIT_JMPPIN = isa_pkg::WAIT_JMPPIN;

  (* keep *) wire [2:0] k_IN_PINS = isa_pkg::IN_PINS;
  (* keep *) wire [2:0] k_IN_X    = isa_pkg::IN_X;
  (* keep *) wire [2:0] k_IN_Y    = isa_pkg::IN_Y;
  (* keep *) wire [2:0] k_IN_NULL = isa_pkg::IN_NULL;
  (* keep *) wire [2:0] k_IN_ISR  = isa_pkg::IN_ISR;
  (* keep *) wire [2:0] k_IN_OSR  = isa_pkg::IN_OSR;

  (* keep *) wire [2:0] k_OUT_PINS    = isa_pkg::OUT_PINS;
  (* keep *) wire [2:0] k_OUT_X       = isa_pkg::OUT_X;
  (* keep *) wire [2:0] k_OUT_Y       = isa_pkg::OUT_Y;
  (* keep *) wire [2:0] k_OUT_NULL    = isa_pkg::OUT_NULL;
  (* keep *) wire [2:0] k_OUT_PINDIRS = isa_pkg::OUT_PINDIRS;
  (* keep *) wire [2:0] k_OUT_PC      = isa_pkg::OUT_PC;
  (* keep *) wire [2:0] k_OUT_ISR     = isa_pkg::OUT_ISR;
  (* keep *) wire [2:0] k_OUT_EXEC    = isa_pkg::OUT_EXEC;

  (* keep *) wire [2:0] k_MOV_DST_PINS    = isa_pkg::MOV_DST_PINS;
  (* keep *) wire [2:0] k_MOV_DST_X       = isa_pkg::MOV_DST_X;
  (* keep *) wire [2:0] k_MOV_DST_Y       = isa_pkg::MOV_DST_Y;
  (* keep *) wire [2:0] k_MOV_DST_PINDIRS = isa_pkg::MOV_DST_PINDIRS;
  (* keep *) wire [2:0] k_MOV_DST_EXEC    = isa_pkg::MOV_DST_EXEC;
  (* keep *) wire [2:0] k_MOV_DST_PC      = isa_pkg::MOV_DST_PC;
  (* keep *) wire [2:0] k_MOV_DST_ISR     = isa_pkg::MOV_DST_ISR;
  (* keep *) wire [2:0] k_MOV_DST_OSR     = isa_pkg::MOV_DST_OSR;

  (* keep *) wire [1:0] k_MOV_OP_NONE    = isa_pkg::MOV_OP_NONE;
  (* keep *) wire [1:0] k_MOV_OP_INVERT  = isa_pkg::MOV_OP_INVERT;
  (* keep *) wire [1:0] k_MOV_OP_REVERSE = isa_pkg::MOV_OP_REVERSE;

  (* keep *) wire [2:0] k_MOV_SRC_PINS   = isa_pkg::MOV_SRC_PINS;
  (* keep *) wire [2:0] k_MOV_SRC_X      = isa_pkg::MOV_SRC_X;
  (* keep *) wire [2:0] k_MOV_SRC_Y      = isa_pkg::MOV_SRC_Y;
  (* keep *) wire [2:0] k_MOV_SRC_NULL   = isa_pkg::MOV_SRC_NULL;
  (* keep *) wire [2:0] k_MOV_SRC_STATUS = isa_pkg::MOV_SRC_STATUS;
  (* keep *) wire [2:0] k_MOV_SRC_ISR    = isa_pkg::MOV_SRC_ISR;
  (* keep *) wire [2:0] k_MOV_SRC_OSR    = isa_pkg::MOV_SRC_OSR;

  (* keep *) wire [2:0] k_EXT_CRC    = isa_pkg::EXT_CRC;
  (* keep *) wire [2:0] k_EXT_CRCLD  = isa_pkg::EXT_CRCLD;
  (* keep *) wire [2:0] k_EXT_CRCRD  = isa_pkg::EXT_CRCRD;
  (* keep *) wire [2:0] k_EXT_FITRIG = isa_pkg::EXT_FITRIG;

  (* keep *) wire [1:0] k_BSRC_OSR_LSB = isa_pkg::BSRC_OSR_LSB;
  (* keep *) wire [1:0] k_BSRC_OSR_MSB = isa_pkg::BSRC_OSR_MSB;
  (* keep *) wire [1:0] k_BSRC_ISR_MSB = isa_pkg::BSRC_ISR_MSB;
  (* keep *) wire [1:0] k_BSRC_ISR_LSB = isa_pkg::BSRC_ISR_LSB;

  (* keep *) wire [2:0] k_SET_PINS    = isa_pkg::SET_PINS;
  (* keep *) wire [2:0] k_SET_X       = isa_pkg::SET_X;
  (* keep *) wire [2:0] k_SET_Y       = isa_pkg::SET_Y;
  (* keep *) wire [2:0] k_SET_PINDIRS = isa_pkg::SET_PINDIRS;

endmodule
