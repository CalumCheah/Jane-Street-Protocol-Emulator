// Test wrapper for pio_pkg: exposes the helper functions, profile_reset(),
// constants, struct widths, and every struct field as a named probe wire.
// Raw packed vectors go in; probes read the fields back through the struct
// types, so the test can check the packed layout against the doc.
// Uses explicit pio_pkg:: references (Yosys 0.33 does not accept import).

`default_nettype none

module pio_pkg_tb (
    input  logic [7:0]  v,
    input  logic [2:0]  base,
    input  logic [3:0]  count,
    output logic [7:0]  rotl,
    output logic [7:0]  rotr,
    output logic [7:0]  mask,
    output logic [116:0] prof_rst,
    input  logic [116:0] prof_in,
    input  logic [57:0]  fi_in,
    input  logic [77:0]  dec_in
);

  assign rotl     = pio_pkg::rotl8(v, base);
  assign rotr     = pio_pkg::rotr8(v, base);
  assign mask     = pio_pkg::range_mask8(base, count);
  // Procedural call: Icarus 12 miscompiles a zero-argument function in a
  // continuous assign.
  always_comb prof_rst = pio_pkg::profile_reset();

  pio_pkg::profile_t prof;
  pio_pkg::fi_cfg_t  fi;
  pio_pkg::dec_t     dec;
  assign prof = prof_in;
  assign fi   = fi_in;
  assign dec  = dec_in;

  // ---- Constants and widths ----
  (* keep *) wire [31:0] c_N_PINS     = pio_pkg::N_PINS;
  (* keep *) wire [31:0] c_INSTR_W    = pio_pkg::INSTR_W;
  (* keep *) wire [31:0] c_IMEM_WORDS = pio_pkg::IMEM_WORDS;
  (* keep *) wire [31:0] c_PC_W       = pio_pkg::PC_W;
  (* keep *) wire [31:0] c_N_PAGES    = pio_pkg::N_PAGES;
  (* keep *) wire [31:0] c_PAGE_WORDS = pio_pkg::PAGE_WORDS;
  (* keep *) wire [31:0] c_N_PROFILES = pio_pkg::N_PROFILES;
  (* keep *) wire [31:0] c_FIFO_DEPTH = pio_pkg::FIFO_DEPTH;
  (* keep *) wire [15:0] c_CHIP_ID    = pio_pkg::CHIP_ID;

  (* keep *) wire [1:0] c_SM_STOPPED = pio_pkg::SM_STOPPED;
  (* keep *) wire [1:0] c_SM_RUNNING = pio_pkg::SM_RUNNING;
  (* keep *) wire [1:0] c_SM_FAULTED = pio_pkg::SM_FAULTED;

  // $bits of a signal of each type (Yosys 0.33 rejects $bits(pkg::type)).
  pio_pkg::sm_state_e  t_sm_state;
  pio_pkg::execctrl_t  t_execctrl;
  pio_pkg::shiftctrl_t t_shiftctrl;
  pio_pkg::pinctrl_t   t_pinctrl;
  (* keep *) wire [31:0] w_sm_state_e  = $bits(t_sm_state);
  (* keep *) wire [31:0] w_execctrl_t  = $bits(t_execctrl);
  (* keep *) wire [31:0] w_shiftctrl_t = $bits(t_shiftctrl);
  (* keep *) wire [31:0] w_pinctrl_t   = $bits(t_pinctrl);
  (* keep *) wire [31:0] w_profile_t   = $bits(prof);
  (* keep *) wire [31:0] w_fi_cfg_t    = $bits(fi);
  (* keep *) wire [31:0] w_dec_t       = $bits(dec);

  // ---- profile_t fields ----
  (* keep *) wire [8:0]  p_entry_pc            = prof.entry_pc;
  (* keep *) wire [15:0] p_clkdiv_int          = prof.clkdiv_int;
  (* keep *) wire [7:0]  p_clkdiv_frac         = prof.clkdiv_frac;
  (* keep *) wire [15:0] p_exec_pages          = prof.exec.pages;
  (* keep *) wire [8:0]  p_exec_wrap_bottom    = prof.exec.wrap_bottom;
  (* keep *) wire [8:0]  p_exec_wrap_top       = prof.exec.wrap_top;
  (* keep *) wire [2:0]  p_exec_jmp_pin        = prof.exec.jmp_pin;
  (* keep *) wire        p_exec_side_en        = prof.exec.side_en;
  (* keep *) wire        p_exec_side_pindir    = prof.exec.side_pindir;
  (* keep *) wire        p_exec_status_sel     = prof.exec.status_sel;
  (* keep *) wire [3:0]  p_exec_status_n       = prof.exec.status_n;
  (* keep *) wire        p_shift_autopush      = prof.shift.autopush;
  (* keep *) wire        p_shift_autopull      = prof.shift.autopull;
  (* keep *) wire [4:0]  p_shift_push_thresh   = prof.shift.push_thresh;
  (* keep *) wire [4:0]  p_shift_pull_thresh   = prof.shift.pull_thresh;
  (* keep *) wire        p_shift_in_shiftdir   = prof.shift.in_shiftdir;
  (* keep *) wire        p_shift_out_shiftdir  = prof.shift.out_shiftdir;
  (* keep *) wire        p_shift_fjoin_tx      = prof.shift.fjoin_tx;
  (* keep *) wire        p_shift_fjoin_rx      = prof.shift.fjoin_rx;
  (* keep *) wire        p_shift_host16        = prof.shift.host16;
  (* keep *) wire [2:0]  p_pins_out_base       = prof.pins.out_base;
  (* keep *) wire [3:0]  p_pins_out_count      = prof.pins.out_count;
  (* keep *) wire [2:0]  p_pins_set_base       = prof.pins.set_base;
  (* keep *) wire [3:0]  p_pins_set_count      = prof.pins.set_count;
  (* keep *) wire [2:0]  p_pins_sideset_base   = prof.pins.sideset_base;
  (* keep *) wire [2:0]  p_pins_sideset_count  = prof.pins.sideset_count;
  (* keep *) wire [2:0]  p_pins_in_base        = prof.pins.in_base;

  // ---- fi_cfg_t fields ----
  (* keep *) wire        f_trig_src    = fi.trig_src;
  (* keep *) wire [2:0]  f_target      = fi.target;
  (* keep *) wire [2:0]  f_trigger     = fi.trigger;
  (* keep *) wire        f_edge_rising = fi.edge_rising;
  (* keep *) wire [1:0]  f_mode        = fi.mode;
  (* keep *) wire [15:0] f_count       = fi.count;
  (* keep *) wire [15:0] f_delay       = fi.delay;
  (* keep *) wire [15:0] f_width       = fi.width;

  // ---- dec_t fields ----
  (* keep *) wire [2:0] d_op       = dec.op;
  (* keep *) wire       d_reserved = dec.reserved;
  (* keep *) wire [8:0] d_delay    = dec.delay;
  (* keep *) wire       d_ss_valid = dec.ss_valid;
  (* keep *) wire [4:0] d_ss_data  = dec.ss_data;
  (* keep *) wire [2:0] d_ss_width = dec.ss_width;
  (* keep *) wire [2:0] d_jmp_cond = dec.jmp_cond;
  (* keep *) wire [3:0] d_jmp_pg   = dec.jmp_pg;
  (* keep *) wire [4:0] d_jmp_addr = dec.jmp_addr;
  (* keep *) wire       d_wait_pol = dec.wait_pol;
  (* keep *) wire [1:0] d_wait_src = dec.wait_src;
  (* keep *) wire [4:0] d_wait_idx = dec.wait_idx;
  (* keep *) wire [2:0] d_sd       = dec.sd;
  (* keep *) wire [5:0] d_bitcount = dec.bitcount;
  (* keep *) wire       d_is_pull  = dec.is_pull;
  (* keep *) wire       d_if_flag  = dec.if_flag;
  (* keep *) wire       d_block    = dec.block;
  (* keep *) wire [1:0] d_mov_op   = dec.mov_op;
  (* keep *) wire [2:0] d_mov_src  = dec.mov_src;
  (* keep *) wire [12:0] d_set_data = dec.set_data;
  (* keep *) wire [2:0]  d_ext_sub  = dec.ext_sub;
  (* keep *) wire [1:0]  d_crc_bsrc = dec.crc_bsrc;
  (* keep *) wire        d_crc_dir  = dec.crc_dir;

endmodule
