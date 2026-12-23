// pio_pkg: shared constants, types and helper functions.
// Interface reference: docs/rtl-modules/pkg_pio_pkg.md
// Struct fields are listed MSB first (packed order), as in the doc.

`default_nettype none

package pio_pkg;

  // ---- Constants ----
  localparam int          N_PINS     = 8;         // protocol pins (uio)
  localparam int          INSTR_W    = 32;        // XT [31:16] + PIO core [15:0]
  localparam int          IMEM_WORDS = 512;       // SRAM words (timing fallback: 256 x 32 macro)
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

  // ---- Why the SM faulted (STATUS[7:6]) ----
  typedef enum logic [1:0] {
    FAULT_NONE     = 2'd0,
    FAULT_RESERVED = 2'd1,  // reserved encoding at PC
    FAULT_PAGE     = 2'd2   // PC in a page outside the profile's PAGES
  } fault_cause_e;

  // ---- Profile registers ----

  // 45 bits
  typedef struct packed {
    logic [15:0] pages;        // pages the program uses
    logic [8:0]  wrap_bottom;
    logic [8:0]  wrap_top;
    logic [2:0]  jmp_pin;
    logic        side_en;
    logic        side_pindir;
    logic        status_sel;   // 0 TX level, 1 RX level
    logic [3:0]  status_n;
    logic        host16;       // EXECCTRL2[7]: 16-bit host FIFO transfers
  } execctrl_t;

  // 16 bits
  typedef struct packed {
    logic       autopush;
    logic       autopull;
    logic [4:0] push_thresh;  // 0 means 32
    logic [4:0] pull_thresh;  // 0 means 32
    logic       in_shiftdir;  // 1 right
    logic       out_shiftdir; // 1 right
    logic       fjoin_tx;
    logic       fjoin_rx;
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

  // 126 bits
  typedef struct packed {
    logic [8:0]  entry_pc;
    logic [8:0]  idle_pc;      // IDLE = stalled with PC == IDLE_PC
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
  // select all 8 pins (register_map refuses them; this keeps the function
  // total).
  function automatic logic [7:0] range_mask8(input logic [2:0] base, input logic [3:0] count);
    logic [7:0] m;
    if (count >= 4'd8) m = 8'hFF;
    else               m = (8'h01 << count[2:0]) - 8'h01;
    range_mask8 = rotl8(m, base);
  endfunction

  // Profile reset values (see the tables in pkg_pio_pkg.md).
  // Written as one concatenation in packed order: Yosys 0.33 cannot elaborate
  // a function that fills a struct-typed local by member assignment.
  // Call it from procedural code (always blocks), not from a continuous
  // assign: Icarus 12 miscompiles a zero-argument function in an assign.
  function automatic profile_t profile_reset();
    profile_reset = {
      9'd0,       // entry_pc
      9'd0,       // idle_pc
      16'd1,      // clkdiv_int
      8'd0,       // clkdiv_frac
      // exec: pages, wrap_bottom, wrap_top, jmp_pin,
      //       side_en, side_pindir, status_sel, status_n, host16
      16'h0001, 9'd0, 9'd511, 3'd0,
      1'b0, 1'b0, 1'b0, 4'd0, 1'b0,
      // shift: autopush, autopull, push_thresh, pull_thresh, in_shiftdir,
      //        out_shiftdir, fjoin_tx, fjoin_rx
      1'b0, 1'b0, 5'd0, 5'd0, 1'b1,
      1'b1, 1'b0, 1'b0,
      // pins: out_base, out_count, set_base, set_count, sideset_base,
      //       sideset_count, in_base
      3'd0, 4'd0, 3'd0, 4'd0, 3'd0,
      3'd0, 3'd0
    };
  endfunction

endpackage
