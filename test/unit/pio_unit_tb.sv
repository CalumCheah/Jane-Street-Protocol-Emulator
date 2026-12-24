// Test wrapper for pio_unit: the unit and the instruction SRAM (pio_imem over
// IHP's behavioral model), wired as tt_um_pio_engine wires them. The profile
// comes in as a flat vector in profile_t packed order.

`default_nettype none

module pio_unit_tb (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [125:0] cfg_bits,
    input  wire [7:0]   pin_en,
    input  wire [7:0]   park_en,
    input  wire [7:0]   park_val,
    input  wire         enable,
    input  wire         restart_pulse,
    input  wire         clear_fault_pulse,
    input  wire [7:0]   pins_in,
    input  wire         txf_push,
    input  wire [31:0]  txf_wdata,
    output wire         txf_full,
    input  wire         rxf_pop,
    output wire [31:0]  rxf_rdata,
    output wire         rxf_empty,
    output wire [3:0]   tx_level,
    output wire [3:0]   rx_level,
    input  wire         fifo_clear_tx,
    input  wire         fifo_clear_rx,
    output wire [1:0]   state,
    output wire [1:0]   fault_cause,
    output wire         running,
    output wire         stalled,
    output wire         idle,
    output wire [8:0]   pc,
    output wire         evt_txstall,
    output wire         evt_rxstall,
    output wire         fi_trig_pulse,
    output wire [7:0]   pin_out_d,
    output wire [7:0]   pin_dir_d,
    // host side of IMEM
    input  wire         host_own,
    input  wire         host_we,
    input  wire [8:0]   host_addr,
    input  wire [31:0]  host_wdata
);

  wire [8:0]  imem_addr;
  wire [31:0] imem_data, host_rdata;
  wire [15:0] loaded;

  pio_imem u_imem (
      .clk(clk), .rst_n(rst_n),
      .sm_addr(imem_addr), .sm_rdata(imem_data),
      .host_own(host_own), .host_we(host_we), .host_re(1'b0),
      .host_addr(host_addr), .host_wdata(host_wdata), .host_rdata(host_rdata),
      .load_abort(1'b0), .loaded(loaded)
  );

  pio_unit u_sm0 (
      .clk(clk), .rst_n(rst_n), .cfg(cfg_bits),
      .pin_en(pin_en), .park_en(park_en), .park_val(park_val),
      .enable(enable), .restart_pulse(restart_pulse), .clear_fault_pulse(clear_fault_pulse),
      .imem_addr(imem_addr), .imem_data(imem_data), .pins_in(pins_in),
      .txf_push(txf_push), .txf_wdata(txf_wdata), .txf_full(txf_full),
      .rxf_pop(rxf_pop), .rxf_rdata(rxf_rdata), .rxf_empty(rxf_empty),
      .tx_level(tx_level), .rx_level(rx_level),
      .fifo_clear_tx(fifo_clear_tx), .fifo_clear_rx(fifo_clear_rx),
      .state(state), .fault_cause(fault_cause), .running(running), .stalled(stalled),
      .idle(idle), .pc(pc), .evt_txstall(evt_txstall), .evt_rxstall(evt_rxstall),
      .fi_trig_pulse(fi_trig_pulse), .pin_out_d(pin_out_d), .pin_dir_d(pin_dir_d)
  );

endmodule
