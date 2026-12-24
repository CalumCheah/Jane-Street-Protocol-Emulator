// pio_unit: one complete state machine (divider, core, FIFOs, pin latches).
// Interface reference: docs/rtl-modules/pio_unit.md
// Wiring only. pio_sm.fetch_addr (the next PC) goes straight to the
// synchronous IMEM, and the SRAM word comes straight back to pio_sm.

`default_nettype none

module pio_unit #(
    parameter int FIFO_DEPTH = 4   // per direction; joined depth is 2x
) (
    input  wire               clk,
    input  wire               rst_n,
    input  pio_pkg::profile_t cfg,
    input  wire [7:0]         pin_en,
    input  wire [7:0]         park_en,
    input  wire [7:0]         park_val,
    input  wire               enable,
    input  wire               restart_pulse,
    input  wire               clear_fault_pulse,
    output wire [8:0]         imem_addr,
    input  wire [31:0]        imem_data,
    input  wire [7:0]         pins_in,
    input  wire               txf_push,
    input  wire [31:0]        txf_wdata,
    output wire               txf_full,
    input  wire               rxf_pop,
    output wire [31:0]        rxf_rdata,
    output wire               rxf_empty,
    output wire [3:0]         tx_level,
    output wire [3:0]         rx_level,
    input  wire               fifo_clear_tx,
    input  wire               fifo_clear_rx,
    output wire [1:0]         state,
    output wire [1:0]         fault_cause,
    output wire               running,
    output wire               stalled,
    output wire               idle,
    output wire [8:0]         pc,
    output wire               evt_txstall,
    output wire               evt_rxstall,
    output wire               fi_trig_pulse,
    output wire [7:0]         pin_out_d,
    output wire [7:0]         pin_dir_d
);

  wire        sm_en;
  wire        tx_empty, tx_pop, rx_full, rx_push;
  wire [31:0] tx_head, rx_wdata;
  wire [7:0]  ss_we, ss_val, pw_we, pw_val;
  wire        ss_dir, pw_dir, restart_park;
  wire [7:0]  out_q, dir_q;   // latch state (formal and debug)

  // Profile fields for the children, through plain wires: Icarus 12 warns
  // (spuriously, the value is right) on a port connection that names a
  // nested struct member, and lint should stay clean.
  wire [15:0] div_int  = cfg.clkdiv_int;
  wire [7:0]  div_frac = cfg.clkdiv_frac;
  wire        join_tx  = cfg.shift.fjoin_tx;
  wire        join_rx  = cfg.shift.fjoin_rx;

  pio_clkdiv u_div (
      .clk          (clk),
      .rst_n        (rst_n),
      .run          (running),
      .restart_pulse(restart_pulse),
      .div_int      (div_int),
      .div_frac     (div_frac),
      .sm_en        (sm_en)
  );

  pio_sm u_core (
      .clk              (clk),
      .rst_n            (rst_n),
      .sm_en            (sm_en),
      .enable           (enable),
      .restart_pulse    (restart_pulse),
      .clear_fault_pulse(clear_fault_pulse),
      .cfg              (cfg),
      .pc               (pc),
      .fetch_addr       (imem_addr),
      .instr            (imem_data),
      .pins_in          (pins_in),
      .tx_empty         (tx_empty),
      .tx_head          (tx_head),
      .tx_pop           (tx_pop),
      .rx_full          (rx_full),
      .rx_push          (rx_push),
      .rx_wdata         (rx_wdata),
      .tx_level         (tx_level),
      .rx_level         (rx_level),
      .ss_we            (ss_we),
      .ss_val           (ss_val),
      .ss_dir           (ss_dir),
      .pw_we            (pw_we),
      .pw_val           (pw_val),
      .pw_dir           (pw_dir),
      .restart_park     (restart_park),
      .state            (state),
      .fault_cause      (fault_cause),
      .running          (running),
      .stalled          (stalled),
      .idle             (idle),
      .evt_txstall      (evt_txstall),
      .evt_rxstall      (evt_rxstall),
      .fi_trig_pulse    (fi_trig_pulse)
  );

  pio_fifo_pair #(.FIFO_DEPTH(FIFO_DEPTH)) u_fifo (
      .clk          (clk),
      .rst_n        (rst_n),
      .join_tx      (join_tx),
      .join_rx      (join_rx),
      .restart_pulse(restart_pulse),
      .clear_tx     (fifo_clear_tx),
      .clear_rx     (fifo_clear_rx),
      .host_push    (txf_push),
      .host_wdata   (txf_wdata),
      .tx_full      (txf_full),
      .host_pop     (rxf_pop),
      .rx_head      (rxf_rdata),
      .rx_empty     (rxf_empty),
      .sm_pop       (tx_pop),
      .tx_head      (tx_head),
      .tx_empty     (tx_empty),
      .sm_push      (rx_push),
      .sm_wdata     (rx_wdata),
      .rx_full      (rx_full),
      .tx_level     (tx_level),
      .rx_level     (rx_level)
  );

  pio_pin_latch u_pins (
      .clk         (clk),
      .rst_n       (rst_n),
      .restart_park(restart_park),
      .pin_en      (pin_en),
      .park_en     (park_en),
      .park_val    (park_val),
      .ss_we       (ss_we),
      .ss_val      (ss_val),
      .ss_dir      (ss_dir),
      .pw_we       (pw_we),
      .pw_val      (pw_val),
      .pw_dir      (pw_dir),
      .out_d       (pin_out_d),
      .dir_d       (pin_dir_d),
      .out_q       (out_q),
      .dir_q       (dir_q)
  );

endmodule
