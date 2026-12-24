// Test wrapper for register_map: the real profile_regs, pio_imem (over IHP's
// behavioral SRAM model) and pio_fifo_pair around it, wired as
// tt_um_pio_engine wires them. SM status, the SM side of the FIFOs and the
// injector's state are driven by the test.

`default_nettype none

module register_map_tb (
    input  wire         clk,
    input  wire         rst_n,
    // host handshake
    input  wire         req_valid,
    output wire         req_ready,
    input  wire         req_write,
    input  wire [2:0]   req_bank,
    input  wire [7:0]   req_addr,
    input  wire         req_rsvd,
    input  wire [15:0]  req_wdata,
    output wire         rsp_valid,
    output wire [15:0]  rsp_rdata,
    output wire         rsp_error,
    input  wire         rd_commit,
    input  wire         partial_error,
    // SM stubs
    input  wire [1:0]   sm_state,
    input  wire [1:0]   sm_fault_cause,
    input  wire         sm_stalled,
    input  wire         sm_idle,
    input  wire [8:0]   sm_pc,
    input  wire         evt_txstall,
    input  wire         evt_rxstall,
    input  wire [8:0]   sm_addr,
    output wire [31:0]  sm_rdata,
    input  wire         sm_pop,
    input  wire         sm_push,
    input  wire [31:0]  sm_wdata,
    output wire [31:0]  tx_head,
    output wire         tx_empty,
    output wire         rx_full,
    // injector stubs
    input  wire [1:0]   fi_state,
    input  wire         fi_busy,
    // observed outputs
    output wire         sm_enable,
    output wire         sm_restart_pulse,
    output wire         sm_clear_fault_pulse,
    output wire [1:0]   active_prof,
    output wire [125:0] act_cfg,
    output wire         imem_host_own,
    output wire         imem_we,
    output wire         imem_re,
    output wire         imem_load_abort,
    output wire [15:0]  imem_loaded,
    output wire         txf_push,
    output wire         rxf_pop,
    output wire [3:0]   tx_level,
    output wire [3:0]   rx_level,
    output wire         fifo_clear_tx,
    output wire         fifo_clear_rx,
    output wire [7:0]   pin_en,
    output wire [7:0]   od_mask,
    output wire [7:0]   sync_bypass,
    output wire [7:0]   park_en,
    output wire [7:0]   park_val,
    output wire [57:0]  fi_cfg,
    output wire         fi_arm_pulse,
    output wire         fi_cancel_pulse,
    output wire         irq
);

  wire        prof_we;
  wire [1:0]  prof_wsel, prof_rsel;
  wire [3:0]  prof_waddr, prof_raddr;
  wire [15:0] prof_wdata, prof_rdata;
  wire [63:0] prof_pages;
  wire [35:0] prof_entry_pcs;
  wire [8:0]  imem_addr;
  wire [31:0] imem_wdata, imem_rdata, txf_wdata, rxf_rdata;
  wire        txf_full, rxf_empty;
  wire        join_tx = act_cfg[24];   // shift.fjoin_tx
  wire        join_rx = act_cfg[23];   // shift.fjoin_rx

  register_map u_regs (
      .clk(clk), .rst_n(rst_n),
      .req_valid(req_valid), .req_ready(req_ready), .req_write(req_write),
      .req_bank(req_bank), .req_addr(req_addr), .req_rsvd(req_rsvd), .req_wdata(req_wdata),
      .rsp_valid(rsp_valid), .rsp_rdata(rsp_rdata), .rsp_error(rsp_error),
      .rd_commit(rd_commit), .partial_error(partial_error),
      .prof_we(prof_we), .prof_wsel(prof_wsel), .prof_waddr(prof_waddr),
      .prof_wdata(prof_wdata), .prof_rsel(prof_rsel), .prof_raddr(prof_raddr),
      .prof_rdata(prof_rdata), .prof_pages(prof_pages), .prof_entry_pcs(prof_entry_pcs),
      .active_prof(active_prof), .act_cfg(act_cfg),
      .imem_host_own(imem_host_own), .imem_we(imem_we), .imem_re(imem_re),
      .imem_addr(imem_addr), .imem_wdata(imem_wdata), .imem_rdata(imem_rdata),
      .imem_load_abort(imem_load_abort), .imem_loaded(imem_loaded),
      .sm_enable(sm_enable), .sm_restart_pulse(sm_restart_pulse),
      .sm_clear_fault_pulse(sm_clear_fault_pulse), .sm_state(sm_state),
      .sm_fault_cause(sm_fault_cause), .sm_stalled(sm_stalled), .sm_idle(sm_idle),
      .sm_pc(sm_pc), .evt_txstall(evt_txstall), .evt_rxstall(evt_rxstall),
      .txf_push(txf_push), .txf_wdata(txf_wdata), .txf_full(txf_full), .tx_level(tx_level),
      .rxf_pop(rxf_pop), .rxf_rdata(rxf_rdata), .rxf_empty(rxf_empty), .rx_level(rx_level),
      .fifo_clear_tx(fifo_clear_tx), .fifo_clear_rx(fifo_clear_rx),
      .pin_en(pin_en), .od_mask(od_mask), .sync_bypass(sync_bypass),
      .park_en(park_en), .park_val(park_val),
      .fi_cfg(fi_cfg), .fi_arm_pulse(fi_arm_pulse), .fi_cancel_pulse(fi_cancel_pulse),
      .fi_state(fi_state), .fi_busy(fi_busy), .irq(irq)
  );

  profile_regs u_prof (
      .clk(clk), .rst_n(rst_n),
      .we(prof_we), .wsel(prof_wsel), .waddr(prof_waddr), .wdata(prof_wdata),
      .rsel(prof_rsel), .raddr(prof_raddr), .rdata(prof_rdata),
      .active_sel(active_prof), .act_cfg(act_cfg),
      .pages_of(prof_pages), .entry_pc_of(prof_entry_pcs)
  );

  pio_imem u_imem (
      .clk(clk), .rst_n(rst_n),
      .sm_addr(sm_addr), .sm_rdata(sm_rdata),
      .host_own(imem_host_own), .host_we(imem_we), .host_re(imem_re),
      .host_addr(imem_addr), .host_wdata(imem_wdata), .host_rdata(imem_rdata),
      .load_abort(imem_load_abort), .loaded(imem_loaded)
  );

  pio_fifo_pair u_fifo (
      .clk(clk), .rst_n(rst_n),
      .join_tx(join_tx), .join_rx(join_rx), .restart_pulse(sm_restart_pulse),
      .clear_tx(fifo_clear_tx), .clear_rx(fifo_clear_rx),
      .host_push(txf_push), .host_wdata(txf_wdata), .tx_full(txf_full),
      .host_pop(rxf_pop), .rx_head(rxf_rdata), .rx_empty(rxf_empty),
      .sm_pop(sm_pop), .tx_head(tx_head), .tx_empty(tx_empty),
      .sm_push(sm_push), .sm_wdata(sm_wdata), .rx_full(rx_full),
      .tx_level(tx_level), .rx_level(rx_level)
  );

endmodule
