/*
 * Copyright (c) 2024 Your Name
 * SPDX-License-Identifier: Apache-2.0
 */

// tt_um_pio_engine: Tiny Tapeout top level. Wiring and the uo_out map only.
// Interface reference: docs/rtl-modules/tt_um_pio_engine.md
// Instance tree: docs/rtl-modules/README.md
// Struct-typed ports (profile_t, fi_cfg_t) connect through plain vectors of
// the same width, so this file stays plain Verilog.

`default_nettype none

module tt_um_pio_engine (
    input  wire [7:0] ui_in,    // [0] host SCK, [1] host MOSI, [2] host CS_n
    output wire [7:0] uo_out,   // see the uo_out map below
    input  wire [7:0] uio_in,   // protocol pins
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,   // active high: 0 input, 1 output
    input  wire       ena,      // design selected
    input  wire       clk,      // system clock, 60 MHz
    input  wire       rst_n     // raw reset, active low
);

  // ---- Reset ----
  wire rst_s_n;

  reset_sync u_rst (
      .clk      (clk),
      .rst_n_in (rst_n),
      .rst_n_out(rst_s_n)
  );

  // ---- Nets ----
  // host link
  wire        req_valid, req_ready, req_write, req_rsvd;
  wire [2:0]  req_bank;
  wire [7:0]  req_addr;
  wire [15:0] req_wdata;
  wire        rsp_valid, rsp_error, rd_commit, partial_error;
  wire [15:0] rsp_rdata;
  wire        spi_miso;
  // profiles
  wire        prof_we;
  wire [1:0]  prof_wsel, prof_rsel, active_prof;
  wire [3:0]  prof_waddr, prof_raddr;
  wire [15:0] prof_wdata, prof_rdata;
  wire [63:0] prof_pages;
  wire [35:0] prof_entry_pcs;
  wire [125:0] act_cfg;             // pio_pkg::profile_t
  // instruction memory
  wire        imem_host_own, imem_we, imem_re, imem_load_abort;
  wire [8:0]  imem_addr, sm_addr;
  wire [31:0] imem_wdata, imem_rdata, sm_rdata;
  wire [15:0] imem_loaded;
  // state machine
  wire        sm_enable, sm_restart_pulse, sm_clear_fault_pulse;
  wire [1:0]  sm_state, sm_fault_cause;
  wire        sm_running, sm_stalled, sm_idle;
  wire [8:0]  sm_pc;
  wire        evt_txstall, evt_rxstall, fi_trig_pulse;
  // FIFOs
  wire        txf_push, txf_full, rxf_pop, rxf_empty, fifo_clear_tx, fifo_clear_rx;
  wire [31:0] txf_wdata, rxf_rdata;
  wire [3:0]  tx_level, rx_level;
  // pins and injector
  wire [7:0]  pin_en, od_mask, sync_bypass, park_en, park_val;
  wire [7:0]  pin_out_d, pin_dir_d, pins_in;
  wire [57:0] fi_cfg;               // pio_pkg::fi_cfg_t
  wire        fi_arm_pulse, fi_cancel_pulse, fi_busy, fi_active_d, fi_active_q;
  wire [1:0]  fi_state;
  wire        irq;

  // fi_cfg_t fields used by the fabric (packed order: trig_src, target,
  // trigger, edge_rising, mode, count, delay, width)
  wire [2:0]  fi_target = fi_cfg[56:54];
  wire [1:0]  fi_mode   = fi_cfg[49:48];

  // ---- Host link ----
  host_spi u_spi (
      .clk          (clk),
      .rst_n        (rst_s_n),
      .spi_sck      (ui_in[0]),
      .spi_mosi     (ui_in[1]),
      .spi_cs_n     (ui_in[2]),
      .spi_miso     (spi_miso),
      .req_valid    (req_valid),
      .req_ready    (req_ready),
      .req_write    (req_write),
      .req_bank     (req_bank),
      .req_addr     (req_addr),
      .req_rsvd     (req_rsvd),
      .req_wdata    (req_wdata),
      .rsp_valid    (rsp_valid),
      .rsp_rdata    (rsp_rdata),
      .rsp_error    (rsp_error),
      .rd_commit    (rd_commit),
      .partial_error(partial_error)
  );

  register_map u_regs (
      .clk                 (clk),
      .rst_n               (rst_s_n),
      .req_valid           (req_valid),
      .req_ready           (req_ready),
      .req_write           (req_write),
      .req_bank            (req_bank),
      .req_addr            (req_addr),
      .req_rsvd            (req_rsvd),
      .req_wdata           (req_wdata),
      .rsp_valid           (rsp_valid),
      .rsp_rdata           (rsp_rdata),
      .rsp_error           (rsp_error),
      .rd_commit           (rd_commit),
      .partial_error       (partial_error),
      .prof_we             (prof_we),
      .prof_wsel           (prof_wsel),
      .prof_waddr          (prof_waddr),
      .prof_wdata          (prof_wdata),
      .prof_rsel           (prof_rsel),
      .prof_raddr          (prof_raddr),
      .prof_rdata          (prof_rdata),
      .prof_pages          (prof_pages),
      .prof_entry_pcs      (prof_entry_pcs),
      .active_prof         (active_prof),
      .act_cfg             (act_cfg),
      .imem_host_own       (imem_host_own),
      .imem_we             (imem_we),
      .imem_re             (imem_re),
      .imem_addr           (imem_addr),
      .imem_wdata          (imem_wdata),
      .imem_rdata          (imem_rdata),
      .imem_load_abort     (imem_load_abort),
      .imem_loaded         (imem_loaded),
      .sm_enable           (sm_enable),
      .sm_restart_pulse    (sm_restart_pulse),
      .sm_clear_fault_pulse(sm_clear_fault_pulse),
      .sm_state            (sm_state),
      .sm_fault_cause      (sm_fault_cause),
      .sm_stalled          (sm_stalled),
      .sm_idle             (sm_idle),
      .sm_pc               (sm_pc),
      .evt_txstall         (evt_txstall),
      .evt_rxstall         (evt_rxstall),
      .txf_push            (txf_push),
      .txf_wdata           (txf_wdata),
      .txf_full            (txf_full),
      .tx_level            (tx_level),
      .rxf_pop             (rxf_pop),
      .rxf_rdata           (rxf_rdata),
      .rxf_empty           (rxf_empty),
      .rx_level            (rx_level),
      .fifo_clear_tx       (fifo_clear_tx),
      .fifo_clear_rx       (fifo_clear_rx),
      .pin_en              (pin_en),
      .od_mask             (od_mask),
      .sync_bypass         (sync_bypass),
      .park_en             (park_en),
      .park_val            (park_val),
      .fi_cfg              (fi_cfg),
      .fi_arm_pulse        (fi_arm_pulse),
      .fi_cancel_pulse     (fi_cancel_pulse),
      .fi_state            (fi_state),
      .fi_busy             (fi_busy),
      .irq                 (irq)
  );

  // ---- Profiles and instruction memory ----
  profile_regs u_prof (
      .clk        (clk),
      .rst_n      (rst_s_n),
      .we         (prof_we),
      .wsel       (prof_wsel),
      .waddr      (prof_waddr),
      .wdata      (prof_wdata),
      .rsel       (prof_rsel),
      .raddr      (prof_raddr),
      .rdata      (prof_rdata),
      .active_sel (active_prof),
      .act_cfg    (act_cfg),
      .pages_of   (prof_pages),
      .entry_pc_of(prof_entry_pcs)
  );

  pio_imem u_imem (
      .clk       (clk),
      .rst_n     (rst_s_n),
      .sm_addr   (sm_addr),
      .sm_rdata  (sm_rdata),
      .host_own  (imem_host_own),
      .host_we   (imem_we),
      .host_re   (imem_re),
      .host_addr (imem_addr),
      .host_wdata(imem_wdata),
      .host_rdata(imem_rdata),
      .load_abort(imem_load_abort),
      .loaded    (imem_loaded)
  );

  // ---- State machine ----
  pio_unit u_sm0 (
      .clk              (clk),
      .rst_n            (rst_s_n),
      .cfg              (act_cfg),
      .pin_en           (pin_en),
      .park_en          (park_en),
      .park_val         (park_val),
      .enable           (sm_enable),
      .restart_pulse    (sm_restart_pulse),
      .clear_fault_pulse(sm_clear_fault_pulse),
      .imem_addr        (sm_addr),
      .imem_data        (sm_rdata),
      .pins_in          (pins_in),
      .txf_push         (txf_push),
      .txf_wdata        (txf_wdata),
      .txf_full         (txf_full),
      .rxf_pop          (rxf_pop),
      .rxf_rdata        (rxf_rdata),
      .rxf_empty        (rxf_empty),
      .tx_level         (tx_level),
      .rx_level         (rx_level),
      .fifo_clear_tx    (fifo_clear_tx),
      .fifo_clear_rx    (fifo_clear_rx),
      .state            (sm_state),
      .fault_cause      (sm_fault_cause),
      .running          (sm_running),
      .stalled          (sm_stalled),
      .idle             (sm_idle),
      .pc               (sm_pc),
      .evt_txstall      (evt_txstall),
      .evt_rxstall      (evt_rxstall),
      .fi_trig_pulse    (fi_trig_pulse),
      .pin_out_d        (pin_out_d),
      .pin_dir_d        (pin_dir_d)
  );

  // ---- Fault injector and pins ----
  fault_injector u_fi (
      .clk           (clk),
      .rst_n         (rst_s_n),
      .cfg           (fi_cfg),
      .ext_trig_pulse(fi_trig_pulse),
      .arm_pulse     (fi_arm_pulse),
      .cancel_pulse  (fi_cancel_pulse),
      .pins_in       (pins_in),
      .sm_running    (sm_running),
      .active_d      (fi_active_d),
      .active_q      (fi_active_q),
      .state         (fi_state),
      .busy          (fi_busy)
  );

  gpio_fabric u_fab (
      .clk        (clk),
      .rst_n      (rst_s_n),
      .out_d      (pin_out_d),
      .dir_d      (pin_dir_d),
      .sm_running (sm_running),
      .pin_en     (pin_en),
      .od_mask    (od_mask),
      .sync_bypass(sync_bypass),
      .park_en    (park_en),
      .park_val   (park_val),
      .fi_active_d(fi_active_d),
      .fi_target  (fi_target),
      .fi_mode    (fi_mode),
      .ena        (ena),
      .uio_in     (uio_in),
      .uio_out    (uio_out),
      .uio_oe     (uio_oe),
      .pins_in    (pins_in)
  );

  // ---- uo_out map ----
  assign uo_out[0] = spi_miso;
  assign uo_out[1] = irq;
  assign uo_out[2] = ~rxf_empty;
  assign uo_out[3] = ~txf_full;
  assign uo_out[4] = sm_idle;
  assign uo_out[5] = sm_running;
  assign uo_out[6] = (sm_state == 2'd3);   // SM_FAULTED
  assign uo_out[7] = fi_active_q;

  wire _unused = &{ui_in[7:3], 1'b0};

endmodule
