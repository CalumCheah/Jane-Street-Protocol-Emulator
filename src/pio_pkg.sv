// pio_pkg: shared constants, types and helper functions.
// Interface reference: docs/rtl-modules/pkg_pio_pkg.md
// Struct fields are listed MSB first (packed order), as in the doc.

`default_nettype none

package pio_pkg;

  // ---- Constants ----
  localparam int          N_PINS     = 8;         // protocol pins (uio)
  localparam int          INSTR_W    = 32;        // XT [31:16] + PIO core [15:0]
  localparam int          IMEM_WORDS = 512;       // SRAM words (fallbacks: 256 SRAM, 128 flops)
  localparam int          PC_W       = 9;         // log2(IMEM_WORDS)
  localparam int          N_PAGES    = 16;        // 32-word pages
  localparam int          PAGE_WORDS = 32;        // words per page
  localparam int          N_PROFILES = 4;         // profile banks
  localparam int          FIFO_DEPTH = 4;         // per direction (growth: 16)
  localparam logic [15:0] CHIP_ID    = 16'h5045;  // ID register

  // ---- SM state ----
  typedef enum logic [1:0] {
    SM_STOPPED = 2'd0,
    SM_RUNNING = 2'd1,
    SM_FAULTED = 2'd3     // 2'd2 unused
  } sm_state_e;

  // ---- Profile registers ----

  // 44 bits
  typedef struct packed {
    logic [15:0] pages;        // pages the program uses
    logic [8:0]  wrap_bottom;
    logic [8:0]  wrap_top;
    logic [2:0]  jmp_pin;
    logic        side_en;
    logic        side_pindir;
    logic        status_sel;   // 0 TX level, 1 RX level
    logic [3:0]  status_n;
  } execctrl_t;

  // 17 bits
  typedef struct packed {
    logic       autopush;
    logic       autopull;
    logic [4:0] push_thresh;  // 0 means 32
    logic [4:0] pull_thresh;  // 0 means 32
    logic       in_shiftdir;  // 1 right
    logic       out_shiftdir; // 1 right
    logic       fjoin_tx;
    logic       fjoin_rx;
    logic       host16;
  } shiftctrl_t;

  // 23 bits
  typedef struct packed {
    logic [2:0] out_base;
    logic [3:0] out_count;     // 0 to 8
    logic [2:0] set_base;
    logic [3:0] set_count;     // 0 to 8
    logic [2:0] sideset_base;
    logic [2:0] sideset_count; // 0 to 5, includes enable bit
    logic [2:0] in_base;
  } pinctrl_t;

  // 117 bits
  typedef struct packed {
    logic [8:0]  entry_pc;
    logic [15:0] clkdiv_int;   // 0 means 65,536
    logic [7:0]  clkdiv_frac;
    execctrl_t   exec;
    shiftctrl_t  shift;
    pinctrl_t    pins;
  } profile_t;

  // ---- Fault injector settings (58 bits) ----
  typedef struct packed {
    logic        trig_src;     // 0 pin edges, 1 EXT FITRIG events
    logic [2:0]  target;       // pin to disturb
    logic [2:0]  trigger;      // pin whose edges are counted
    logic        edge_rising;  // 1 rising, 0 falling
    logic [1:0]  mode;         // 0 low, 1 high, 2 release, 3 invert
    logic [15:0] count;        // edges to count, 1 to 65,535
    logic [15:0] delay;        // cycles after the last edge, 0 to 65,535
    logic [15:0] width;        // disturbance cycles, 1 to 65,535
  } fi_cfg_t;

  // ---- Decoded instruction, output of pio_decode (78 bits) ----
  typedef struct packed {
    logic [2:0]  op;        // opcode
    logic        reserved;  // reserved encoding; SM faults
    logic [8:0]  delay;     // {DLYHI, delay bits left after side-set}
    logic        ss_valid;  // side-set applies to this instruction
    logic [4:0]  ss_data;   // side-set value, right-aligned, enable bit removed
    logic [2:0]  ss_width;  // side-set data bits
    logic [2:0]  jmp_cond;
    logic [3:0]  jmp_pg;    // JMP page offset (XT PG)
    logic [4:0]  jmp_addr;  // JMP address within the target page
    logic        wait_pol;
    logic [1:0]  wait_src;
    logic [4:0]  wait_idx;
    logic [2:0]  sd;        // source/destination for IN, OUT, MOV dst, SET
    logic [5:0]  bitcount;  // IN/OUT count 1 to 32 (0 decoded as 32)
    logic        is_pull;   // 1 PULL, 0 PUSH
    logic        if_flag;   // iffull (PUSH) or ifempty (PULL)
    logic        block;     // blocking PUSH/PULL
    logic [1:0]  mov_op;
    logic [2:0]  mov_src;
    logic [12:0] set_data;  // SET literal {OPX, data}
    logic [2:0]  ext_sub;   // EXT sub-op
    logic [1:0]  crc_bsrc;  // CRC bit source
    logic        crc_dir;   // CRC direction: 0 reflected, 1 normal
  } dec_t;

  // ---- Helpers ----

  // Rotate left by base: program-relative pin vector to absolute pins.
  function automatic logic [7:0] rotl8(input logic [7:0] v, input logic [2:0] base);
    logic [15:0] t;
    t = {v, v} << base;
    rotl8 = t[15:8];
  endfunction

  // Rotate right by base: absolute pins to program-relative.
  function automatic logic [7:0] rotr8(input logic [7:0] v, input logic [2:0] base);
    logic [15:0] t;
    t = {v, v} >> base;
    rotr8 = t[7:0];
  endfunction

  // `count` pins starting at `base`, wrapping modulo 8. Counts above 8
  // select all 8 pins (there are only 8 to select).
  function automatic logic [7:0] range_mask8(input logic [2:0] base, input logic [3:0] count);
    logic [7:0] m;
    if (count >= 4'd8) m = 8'hFF;
    else               m = (8'h01 << count[2:0]) - 8'h01;
    range_mask8 = rotl8(m, base);
  endfunction

  // RP2040-style profile reset values (see the tables in pkg_pio_pkg.md).
  // Written as one concatenation in packed order: Yosys 0.33 cannot elaborate
  // a function that fills a struct-typed local by member assignment.
  // Call it from procedural code (always blocks), not from a continuous
  // assign: Icarus 12 miscompiles a zero-argument function in an assign.
  function automatic profile_t profile_reset();
    profile_reset = {
      9'd0,       // entry_pc
      16'd1,      // clkdiv_int
      8'd0,       // clkdiv_frac
      // exec: pages, wrap_bottom, wrap_top, jmp_pin,
      //       side_en, side_pindir, status_sel, status_n
      16'h0001, 9'd0, 9'd511, 3'd0,
      1'b0, 1'b0, 1'b0, 4'd0,
      // shift: autopush, autopull, push_thresh, pull_thresh, in_shiftdir,
      //        out_shiftdir, fjoin_tx, fjoin_rx, host16
      1'b0, 1'b0, 5'd0, 5'd0, 1'b1,
      1'b1, 1'b0, 1'b0, 1'b0,
      // pins: out_base, out_count, set_base, set_count, sideset_base,
      //       sideset_count, in_base
      3'd0, 4'd0, 3'd0, 4'd0, 3'd0,
      3'd0, 3'd0
    };
  endfunction

endpackage
