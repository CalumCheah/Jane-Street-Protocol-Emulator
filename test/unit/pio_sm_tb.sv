// Test wrapper for pio_sm: the core with the real instruction SRAM
// (pio_imem over IHP's behavioral macro), divider, FIFOs and pin latches,
// wired as pio_unit will wire them. The profile comes in as a flat vector
// (profile_t packed order). Internal registers are exported for the
// cycle-by-cycle model comparison; in a Yosys netlist (SYNTHESIS defined)
// hierarchical references are not available, so dbg_valid is 0 there.

`default_nettype none

module pio_sm_tb (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [125:0] cfg_bits,
    // host side of IMEM
    input  wire         host_own,
    input  wire         host_we,
    input  wire         host_re,
    input  wire [8:0]   host_addr,
    input  wire [31:0]  host_wdata,
    output wire [31:0]  host_rdata,
    // SM controls
    input  wire         enable,
    input  wire         restart_pulse,
    input  wire         clear_fault_pulse,
    input  wire [7:0]   pins_in,
    // host side of the FIFOs
    input  wire         txf_push,
    input  wire [31:0]  txf_wdata,
    output wire         txf_full,
    input  wire         rxf_pop,
    output wire [31:0]  rxf_rdata,
    output wire         rxf_empty,
    output wire [3:0]   tx_level,
    output wire [3:0]   rx_level,
    // pins
    input  wire [7:0]   pin_en,
    input  wire [7:0]   park_en,
    input  wire [7:0]   park_val,
    output wire [7:0]   out_q,
    output wire [7:0]   dir_q,
    // SM outputs
    output wire [8:0]   pc,
    output wire [8:0]   fetch_addr,
    output wire [1:0]   state,
    output wire [1:0]   fault_cause,
    output wire         running,
    output wire         stalled,
    output wire         idle,
    output wire         evt_txstall,
    output wire         evt_rxstall,
    output wire         fi_trig_pulse,
    output wire         sm_en,
    output wire         tx_pop,
    output wire         rx_push,
    output wire [7:0]   ss_we,
    output wire [7:0]   pw_we,
    // debug view of the core
    output wire         dbg_valid,
    output wire [31:0]  dbg_x,
    output wire [31:0]  dbg_y,
    output wire [31:0]  dbg_isr,
    output wire [31:0]  dbg_osr,
    output wire [5:0]   dbg_isr_cnt,
    output wire [5:0]   dbg_osr_cnt,
    output wire [8:0]   dbg_delay,
    output wire [31:0]  dbg_crc,
    output wire [31:0]  dbg_poly,
    output wire         dbg_in_last,
    output wire [31:0]  dbg_word,
    output wire         dbg_issue
);

  pio_pkg::profile_t cfg;
  assign cfg = cfg_bits;

  wire [31:0] imem_data;
  wire        tx_empty, rx_full;
  wire [31:0] tx_head, rx_wdata;
  wire [7:0]  ss_val, pw_val;
  wire        ss_dir, pw_dir, restart_park;
  wire [7:0]  out_d, dir_d;
  wire [15:0] loaded;

  pio_imem u_imem (
      .clk(clk), .rst_n(rst_n),
      .sm_addr(fetch_addr), .sm_rdata(imem_data),
      .host_own(host_own), .host_we(host_we), .host_re(host_re),
      .host_addr(host_addr), .host_wdata(host_wdata), .host_rdata(host_rdata),
      .load_abort(1'b0), .loaded(loaded)
  );

  pio_clkdiv u_div (
      .clk(clk), .rst_n(rst_n),
      .run(running), .restart_pulse(restart_pulse),
      .div_int(cfg.clkdiv_int), .div_frac(cfg.clkdiv_frac),
      .sm_en(sm_en)
  );

  pio_sm u_core (
      .clk(clk), .rst_n(rst_n),
      .sm_en(sm_en), .enable(enable), .restart_pulse(restart_pulse),
      .clear_fault_pulse(clear_fault_pulse),
      .cfg(cfg),
      .pc(pc), .fetch_addr(fetch_addr), .instr(imem_data),
      .pins_in(pins_in),
      .tx_empty(tx_empty), .tx_head(tx_head), .tx_pop(tx_pop),
      .rx_full(rx_full), .rx_push(rx_push), .rx_wdata(rx_wdata),
      .tx_level(tx_level), .rx_level(rx_level),
      .ss_we(ss_we), .ss_val(ss_val), .ss_dir(ss_dir),
      .pw_we(pw_we), .pw_val(pw_val), .pw_dir(pw_dir),
      .restart_park(restart_park),
      .state(state), .fault_cause(fault_cause), .running(running), .stalled(stalled), .idle(idle),
      .evt_txstall(evt_txstall), .evt_rxstall(evt_rxstall),
      .fi_trig_pulse(fi_trig_pulse)
  );

  pio_fifo_pair u_fifo (
      .clk(clk), .rst_n(rst_n),
      .join_tx(cfg.shift.fjoin_tx), .join_rx(cfg.shift.fjoin_rx),
      .restart_pulse(restart_pulse),
      .clear_tx(1'b0), .clear_rx(1'b0),
      .host_push(txf_push), .host_wdata(txf_wdata), .tx_full(txf_full),
      .host_pop(rxf_pop), .rx_head(rxf_rdata), .rx_empty(rxf_empty),
      .sm_pop(tx_pop), .tx_head(tx_head), .tx_empty(tx_empty),
      .sm_push(rx_push), .sm_wdata(rx_wdata), .rx_full(rx_full),
      .tx_level(tx_level), .rx_level(rx_level)
  );

  pio_pin_latch u_pins (
      .clk(clk), .rst_n(rst_n),
      .restart_park(restart_park),
      .pin_en(pin_en), .park_en(park_en), .park_val(park_val),
      .ss_we(ss_we), .ss_val(ss_val), .ss_dir(ss_dir),
      .pw_we(pw_we), .pw_val(pw_val), .pw_dir(pw_dir),
      .out_d(out_d), .dir_d(dir_d), .out_q(out_q), .dir_q(dir_q)
  );

`ifndef SYNTHESIS
  assign dbg_valid   = 1'b1;
  assign dbg_x       = u_core.x_q;
  assign dbg_y       = u_core.y_q;
  assign dbg_isr     = u_core.isr_eff;
  assign dbg_osr     = u_core.osr_eff;
  assign dbg_isr_cnt = u_core.isr_cnt_q;
  assign dbg_osr_cnt = u_core.osr_cnt_q;
  assign dbg_delay   = u_core.delay_q;
  assign dbg_crc     = u_core.crc_q;
  assign dbg_poly    = u_core.poly_q;
  assign dbg_in_last = u_core.in_last_eff;
  assign dbg_word    = u_core.word;
  assign dbg_issue   = u_core.issue;
`else
  assign dbg_valid   = 1'b0;
  assign dbg_x       = 32'd0;
  assign dbg_y       = 32'd0;
  assign dbg_isr     = 32'd0;
  assign dbg_osr     = 32'd0;
  assign dbg_isr_cnt = 6'd0;
  assign dbg_osr_cnt = 6'd0;
  assign dbg_delay   = 9'd0;
  assign dbg_crc     = 32'd0;
  assign dbg_poly    = 32'd0;
  assign dbg_in_last = 1'b0;
  assign dbg_word    = 32'd0;
  assign dbg_issue   = 1'b0;
`endif

endmodule
