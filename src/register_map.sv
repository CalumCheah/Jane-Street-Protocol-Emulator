// register_map: decodes every host request and applies every refusal rule.
// Interface reference and register map: docs/rtl-modules/register_map.md
//
// Timing. A request is registered when accepted (cycle A) and processed in
// cycle A + 1 from those registers: refusal checks, write effects, and the
// response for everything except the first half of an IMEM_DATA read,
// which reads the SRAM in A + 1 and responds in A + 2.
// "Refused" means nothing changes and HOST_ERR is set (first cause kept).
// Writes are refused when processed. A read only looks: its refusal, like
// its effects (RX pop, half-word and IMEM_ADDR advance), is applied at
// rd_commit, when the host has clocked the word out, so a look-ahead read
// the host never takes leaves no trace.
// Control pulses to the SM, FIFOs and injector leave registered, one cycle
// after processing; active_prof changes on the same edge as RESTART.

`default_nettype none

module register_map (
    input  wire               clk,
    input  wire               rst_n,
    // host handshake
    input  wire               req_valid,
    output wire               req_ready,
    input  wire               req_write,
    input  wire [2:0]         req_bank,
    input  wire [7:0]         req_addr,
    input  wire               req_rsvd,
    input  wire [15:0]        req_wdata,
    output wire               rsp_valid,
    output wire [15:0]        rsp_rdata,
    output wire               rsp_error,
    input  wire               rd_commit,
    input  wire               partial_error,
    // profiles
    output wire               prof_we,
    output wire [1:0]         prof_wsel,
    output wire [3:0]         prof_waddr,
    output wire [15:0]        prof_wdata,
    output wire [1:0]         prof_rsel,
    output wire [3:0]         prof_raddr,
    input  wire [15:0]        prof_rdata,
    input  wire [63:0]        prof_pages,
    input  wire [35:0]        prof_entry_pcs,
    output wire [1:0]         active_prof,
    input  pio_pkg::profile_t act_cfg,
    // instruction memory
    output wire               imem_host_own,
    output wire               imem_we,
    output wire               imem_re,
    output wire [8:0]         imem_addr,
    output wire [31:0]        imem_wdata,
    input  wire [31:0]        imem_rdata,
    output wire               imem_load_abort,
    input  wire [15:0]        imem_loaded,
    // state machine
    output wire               sm_enable,
    output wire               sm_restart_pulse,
    output wire               sm_clear_fault_pulse,
    input  wire [1:0]         sm_state,
    input  wire [1:0]         sm_fault_cause,
    input  wire               sm_stalled,
    input  wire               sm_idle,
    input  wire [8:0]         sm_pc,
    input  wire               evt_txstall,
    input  wire               evt_rxstall,
    // FIFOs
    output wire               txf_push,
    output wire [31:0]        txf_wdata,
    input  wire               txf_full,
    input  wire [3:0]         tx_level,
    output wire               rxf_pop,
    input  wire [31:0]        rxf_rdata,
    input  wire               rxf_empty,
    input  wire [3:0]         rx_level,
    output wire               fifo_clear_tx,
    output wire               fifo_clear_rx,
    // pins and injector
    output wire [7:0]         pin_en,
    output wire [7:0]         od_mask,
    output wire [7:0]         sync_bypass,
    output wire [7:0]         park_en,
    output wire [7:0]         park_val,
    output pio_pkg::fi_cfg_t  fi_cfg,
    output wire               fi_arm_pulse,
    output wire               fi_cancel_pulse,
    input  wire [1:0]         fi_state,
    input  wire               fi_busy,
    output wire               irq
);

  // ---- HOST_ERR causes ----
  localparam logic [3:0] C_PARTIAL = 4'd1;
  localparam logic [3:0] C_ADDR    = 4'd2;
  localparam logic [3:0] C_STATE   = 4'd3;
  localparam logic [3:0] C_FIFO    = 4'd4;
  localparam logic [3:0] C_VALUE   = 4'd5;

  // ---- Banks and addresses ----
  localparam logic [2:0] BANK_SM     = 3'd4;
  localparam logic [2:0] BANK_GLOBAL = 3'd7;
  // bank 4
  localparam logic [7:0] R_STATUS   = 8'h00;
  localparam logic [7:0] R_CLEAR    = 8'h01;
  localparam logic [7:0] R_FDEBUG   = 8'h02;
  localparam logic [7:0] R_TXF      = 8'h0A;
  localparam logic [7:0] R_RXF      = 8'h0B;
  localparam logic [7:0] R_DEBUG_PC = 8'h0C;
  // bank 7
  localparam logic [7:0] R_ID          = 8'h00;
  localparam logic [7:0] R_INFO        = 8'h01;
  localparam logic [7:0] R_CTRL        = 8'h02;
  localparam logic [7:0] R_PIN_EN      = 8'h04;
  localparam logic [7:0] R_PINCFG      = 8'h05;
  localparam logic [7:0] R_IRQ_EN      = 8'h06;
  localparam logic [7:0] R_HOST_ERR    = 8'h07;
  localparam logic [7:0] R_IMEM_ADDR   = 8'h08;
  localparam logic [7:0] R_IMEM_DATA   = 8'h09;
  localparam logic [7:0] R_PAGE_STATUS = 8'h0A;
  localparam logic [7:0] R_PARK        = 8'h0B;
  localparam logic [7:0] R_FI_CFG      = 8'h10;
  localparam logic [7:0] R_FI_COUNT    = 8'h11;
  localparam logic [7:0] R_FI_DELAY    = 8'h12;
  localparam logic [7:0] R_FI_WIDTH    = 8'h13;
  localparam logic [7:0] R_FI_CTRL     = 8'h14;

  localparam logic [15:0] INFO_VAL = 16'h0441;  // ISA v4, 512 words, 1 SM

  // ===========================================================================
  // Registers
  // ===========================================================================
  // request pipeline
  logic        proc_q;      // registered request is processed this cycle
  logic        imrd_q;      // IMEM read data arrives this cycle (respond)
  logic        r_write_q, r_rsvd_q;
  logic [2:0]  r_bank_q;
  logic [7:0]  r_addr_q;
  logic [15:0] r_wdata_q;

  // the last read response, finalized or recorded at rd_commit
  typedef enum logic [1:0] {LR_NONE = 2'd0, LR_OTHER = 2'd1, LR_RXF = 2'd2, LR_IMEM = 2'd3} lr_e;
  logic [1:0]  lr_kind_q;
  logic        lr_err_q;
  logic [3:0]  lr_cause_q;

  // owned registers
  logic        enable_q, restart_q, clrf_q, clr_tx_q, clr_rx_q, arm_q, cancel_q;
  logic [1:0]  ctrl_prof_q, active_q;
  logic        err_q;
  logic [3:0]  err_cause_q;
  logic [15:0] irq_en_q;
  logic [7:0]  pin_en_q, od_q, byp_q, park_en_q, park_val_q;
  logic [8:0]  imem_addr_q;
  logic [15:0] imem_hi_q;     // IMEM_DATA write, first half
  logic        imem_wph_q;    // IMEM_DATA write: first half held
  logic        imem_rph_q;    // IMEM_DATA read: first half committed
  logic [15:0] imem_lo_q;     // IMEM_DATA read, second half
  logic [15:0] tx_hi_q;       // TXF, first half
  logic        tx_ph_q;
  logic        rx_ph_q;
  logic        fd_txstall_q, fd_rxstall_q, fd_txover_q, fd_rxunder_q;
  logic [2:0]  fi_target_q, fi_trigger_q;
  logic        fi_edge_q, fi_src_q;
  logic [1:0]  fi_mode_q;
  logic [15:0] fi_count_q, fi_delay_q, fi_width_q;

  // ===========================================================================
  // Decode of the registered request
  // ===========================================================================
  wire running  = (sm_state == pio_pkg::SM_RUNNING);
  wire faulted  = (sm_state == pio_pkg::SM_FAULTED);
  // IMEM belongs to the SM from the CTRL write that enables it.
  wire imem_busy = running | enable_q;

  wire        is_prof   = ~r_bank_q[2];                 // banks 0 to 3
  wire        is_sm     = (r_bank_q == BANK_SM);
  wire        is_global = (r_bank_q == BANK_GLOBAL);
  wire [15:0] d         = r_wdata_q;
  wire        host16    = act_cfg.exec.host16;
  wire        in_right  = act_cfg.shift.in_shiftdir;
  wire        out_right = act_cfg.shift.out_shiftdir;
  wire        tx_complete = host16 | tx_ph_q;

  // Profile register addresses 02 to 0C, all 8 bits checked.
  wire prof_addr_ok = (r_addr_q >= 8'h02) & (r_addr_q <= 8'h0C);
  // Defined bits and range checks of profile registers.
  logic [15:0] prof_mask;
  always_comb begin
    case (r_addr_q)
      8'h02, 8'h05, 8'h0A, 8'h0C: prof_mask = 16'h01FF;
      8'h03, 8'h06, 8'h0B:        prof_mask = 16'hFFFF;
      8'h04:                      prof_mask = 16'h00FF;
      8'h07:                      prof_mask = 16'h3FFF;
      8'h08:                      prof_mask = 16'h01FF;
      8'h09:                      prof_mask = 16'h07FF;
      default:                    prof_mask = 16'h0000;
    endcase
  end
  wire prof_range_bad = ((r_addr_q == 8'h07) & ((d[6:3] > 4'd8) | (d[13:10] > 4'd8))) |
                        ((r_addr_q == 8'h08) & (d[5:3] > 3'd5));
  wire prof_value_bad = ((d & ~prof_mask) != 16'd0) | prof_range_bad;

  // ENABLE check, for the profile that will be active.
  wire [1:0]  en_prof  = d[1] ? d[5:4] : active_q;
  wire [15:0] en_pages = prof_pages[16*en_prof +: 16];
  wire [8:0]  en_entry = prof_entry_pcs[9*en_prof +: 9];
  wire        en_ok    = (en_pages != 16'd0) & en_pages[en_entry[8:5]] &
                         ((en_pages & ~imem_loaded) == 16'd0);

  // FI_CTRL arm checks (cancel wins and needs none).
  wire arm_bad = (fi_count_q == 16'd0) | (fi_width_q == 16'd0) | fi_busy | faulted |
                 ~pin_en_q[fi_target_q];

  // Data-field selects used by the decode below (kept out of the always
  // block, where Icarus 12 widens part-selects to the whole vector).
  wire        d_bit0    = d[0];
  wire        d_restart = d[1];
  wire        d_clr_fifo = d[2] | d[3];
  wire        undef_clear = (d[15:4] != 12'd0);
  wire        undef_hi8   = (d[15:8] != 8'd0);
  wire        undef_err   = (d[15:1] != 15'd0);
  wire        undef_iaddr = (d[15:9] != 7'd0);
  wire        undef_ficfg = (d[15:10] != 6'd0);
  wire        undef_fictl = (d[15:2] != 14'd0);
  wire        arm_only    = d[0] & ~d[1];
  wire [15:0] rxf_hi      = rxf_rdata[31:16];
  wire [15:0] rxf_lo      = rxf_rdata[15:0];
  wire [1:0]  r_prof      = r_bank_q[1:0];

  // Per request: refused, cause, read data, and which register it is.
  logic        bad;
  logic [3:0]  cause;
  logic [15:0] rdata;
  logic [1:0]  rkind;
  always_comb begin
    bad   = 1'b0;
    cause = 4'd0;
    rdata = 16'd0;
    rkind = LR_OTHER;
    if (r_rsvd_q || !(is_prof || is_sm || is_global)) begin
      bad = 1'b1; cause = C_ADDR;                       // banks 5, 6, header bits
    end else if (is_prof) begin
      if (!prof_addr_ok) begin
        bad = 1'b1; cause = C_ADDR;
      end else if (r_write_q) begin
        if (prof_value_bad)                              begin bad = 1'b1; cause = C_VALUE; end
        else if (running && r_prof == active_q)   begin bad = 1'b1; cause = C_STATE; end
      end else begin
        rdata = prof_rdata;
      end
    end else if (is_sm) begin
      case (r_addr_q)
        R_STATUS:   if (r_write_q) begin bad = 1'b1; cause = C_ADDR; end
                    else rdata = {rx_level, tx_level, sm_fault_cause, active_q, sm_idle,
                                  sm_stalled, sm_state};
        R_CLEAR:    if (!r_write_q)                          begin bad = 1'b1; cause = C_ADDR;  end
                    else if (undef_clear)                     begin bad = 1'b1; cause = C_VALUE; end
                    else if (d_clr_fifo && running)          begin bad = 1'b1; cause = C_STATE; end
        R_FDEBUG:   if (r_write_q) begin bad = 1'b1; cause = C_ADDR; end
                    else rdata = {12'd0, fd_rxunder_q, fd_txover_q, fd_rxstall_q, fd_txstall_q};
        R_TXF:      if (!r_write_q)                       begin bad = 1'b1; cause = C_ADDR; end
                    else if (tx_complete && txf_full)     begin bad = 1'b1; cause = C_FIFO; end
        R_RXF: begin
                    rkind = LR_RXF;
                    if (r_write_q)      begin bad = 1'b1; cause = C_ADDR; end
                    else if (rxf_empty) begin bad = 1'b1; cause = C_FIFO; end
                    else if (host16)    rdata = in_right ? rxf_hi : rxf_lo;
                    else                rdata = rx_ph_q ? rxf_lo : rxf_hi;
        end
        R_DEBUG_PC: if (r_write_q) begin bad = 1'b1; cause = C_ADDR; end
                    else rdata = {7'd0, sm_pc};
        default:    begin bad = 1'b1; cause = C_ADDR; end
      endcase
    end else begin  // global bank 7
      case (r_addr_q)
        R_ID:          if (r_write_q) begin bad = 1'b1; cause = C_ADDR; end
                       else rdata = pio_pkg::CHIP_ID;
        R_INFO:        if (r_write_q) begin bad = 1'b1; cause = C_ADDR; end
                       else rdata = INFO_VAL;
        R_CTRL:        if (!r_write_q) rdata = {10'd0, ctrl_prof_q, 3'd0, enable_q};
                       else if ((d & ~16'h0033) != 16'd0) begin bad = 1'b1; cause = C_VALUE; end
                       else if (d_bit0 && !en_ok)         begin bad = 1'b1; cause = C_STATE; end
        R_PIN_EN:      if (!r_write_q) rdata = {8'd0, pin_en_q};
                       else if (undef_hi8)                begin bad = 1'b1; cause = C_VALUE; end
                       else if (running || fi_busy)       begin bad = 1'b1; cause = C_STATE; end
        R_PINCFG:      if (!r_write_q) rdata = {byp_q, od_q};
                       else if (running || fi_busy)       begin bad = 1'b1; cause = C_STATE; end
        R_IRQ_EN:      if (!r_write_q) rdata = irq_en_q;
                       else if ((d & ~16'h0711) != 16'd0) begin bad = 1'b1; cause = C_VALUE; end
        R_HOST_ERR:    if (!r_write_q) rdata = {8'd0, err_cause_q, 3'd0, err_q};
                       else if (undef_err)                begin bad = 1'b1; cause = C_VALUE; end
        R_IMEM_ADDR:   if (!r_write_q) rdata = {7'd0, imem_addr_q};
                       else if (undef_iaddr)              begin bad = 1'b1; cause = C_VALUE; end
        R_IMEM_DATA: begin
                       rkind = LR_IMEM;
                       if (imem_busy) begin bad = 1'b1; cause = C_STATE; end
                       else if (!r_write_q) rdata = imem_lo_q;   // second half
        end
        R_PAGE_STATUS: if (r_write_q) begin bad = 1'b1; cause = C_ADDR; end
                       else rdata = imem_loaded;
        R_PARK:        if (!r_write_q) rdata = {park_val_q, park_en_q};
                       else if (running)                  begin bad = 1'b1; cause = C_STATE; end
        R_FI_CFG:      if (!r_write_q) rdata = {6'd0, fi_src_q, fi_mode_q, fi_edge_q,
                                                fi_trigger_q, fi_target_q};
                       else if (undef_ficfg)              begin bad = 1'b1; cause = C_VALUE; end
                       else if (fi_busy)                  begin bad = 1'b1; cause = C_STATE; end
        R_FI_COUNT:    if (!r_write_q) rdata = fi_count_q;
                       else if (fi_busy)                  begin bad = 1'b1; cause = C_STATE; end
        R_FI_DELAY:    if (!r_write_q) rdata = fi_delay_q;
                       else if (fi_busy)                  begin bad = 1'b1; cause = C_STATE; end
        R_FI_WIDTH:    if (!r_write_q) rdata = fi_width_q;
                       else if (fi_busy)                  begin bad = 1'b1; cause = C_STATE; end
        R_FI_CTRL:     if (!r_write_q) rdata = {14'd0, fi_state};
                       else if (undef_fictl)              begin bad = 1'b1; cause = C_VALUE; end
                       else if (arm_only && arm_bad)      begin bad = 1'b1; cause = C_STATE; end
        default:       begin bad = 1'b1; cause = C_ADDR; end
      endcase
    end
  end

  // Strobes of the request being processed (writes only commit if accepted).
  wire wr_ok   = proc_q & r_write_q & ~bad;
  wire rd_now  = proc_q & ~r_write_q;
  wire w_sm    = wr_ok & is_sm;
  wire w_gl    = wr_ok & is_global;
  // First half of an IMEM_DATA read: read the SRAM now, respond next cycle.
  wire imem_rd1 = rd_now & ~bad & is_global & (r_addr_q == R_IMEM_DATA) & ~imem_rph_q;
  wire imem_wr2 = w_gl & (r_addr_q == R_IMEM_DATA) & imem_wph_q;
  wire tx_push  = w_sm & (r_addr_q == R_TXF) & tx_complete;

  // ===========================================================================
  // Outputs
  // ===========================================================================
  assign req_ready = ~proc_q & ~imrd_q;
  assign rsp_valid = (proc_q & ~imem_rd1) | imrd_q;
  assign rsp_rdata = imrd_q ? imem_rdata[31:16] : (bad ? 16'd0 : rdata);
  assign rsp_error = imrd_q ? 1'b0 : bad;

  assign prof_we    = wr_ok & is_prof;
  assign prof_wsel  = r_bank_q[1:0];
  assign prof_waddr = r_addr_q[3:0];
  assign prof_wdata = r_wdata_q;
  assign prof_rsel  = r_bank_q[1:0];
  assign prof_raddr = r_addr_q[3:0];
  assign active_prof = active_q;

  assign imem_host_own   = ~imem_busy;
  assign imem_we         = imem_wr2;
  assign imem_re         = imem_rd1;
  assign imem_addr       = imem_addr_q;
  assign imem_wdata      = {imem_hi_q, r_wdata_q};

  // RX pop and IMEM read advance are finalized at rd_commit.
  wire   commit_ok       = rd_commit & ~lr_err_q;
  wire   commit_rxf      = commit_ok & (lr_kind_q == LR_RXF);
  wire   commit_imem     = commit_ok & (lr_kind_q == LR_IMEM);
  assign rxf_pop         = commit_rxf & (host16 | rx_ph_q);
  assign imem_load_abort = commit_imem | (w_gl & (r_addr_q == R_IMEM_ADDR));

  assign txf_push  = tx_push;
  assign txf_wdata = host16 ? (out_right ? {16'd0, d} : {d, 16'd0}) : {tx_hi_q, d};

  assign sm_enable            = enable_q;
  assign sm_restart_pulse     = restart_q;
  assign sm_clear_fault_pulse = clrf_q;
  assign fifo_clear_tx        = clr_tx_q;
  assign fifo_clear_rx        = clr_rx_q;
  assign fi_arm_pulse         = arm_q;
  assign fi_cancel_pulse      = cancel_q;

  assign pin_en      = pin_en_q;
  assign od_mask     = od_q;
  assign sync_bypass = byp_q;
  assign park_en     = park_en_q;
  assign park_val    = park_val_q;
  assign fi_cfg      = {fi_src_q, fi_target_q, fi_trigger_q, fi_edge_q, fi_mode_q,
                        fi_count_q, fi_delay_q, fi_width_q};

  wire [15:0] irq_cond = {5'd0, sm_idle, err_q, faulted, 3'd0, ~txf_full, 3'd0, ~rxf_empty};
  assign irq = |(irq_en_q & irq_cond);

  // ===========================================================================
  // Sequential
  // ===========================================================================
  // An error to record this cycle: a refused write, a committed refused
  // read, or CS_n rising mid-word (first cause kept until cleared).
  wire        err_now   = proc_q & r_write_q & bad;
  wire        err_rd    = rd_commit & lr_err_q & (lr_kind_q != LR_NONE);
  wire        err_set   = err_now | err_rd | partial_error;
  wire [3:0]  err_cause = err_now ? cause : (err_rd ? lr_cause_q : C_PARTIAL);
  wire        err_clear = w_gl & (r_addr_q == R_HOST_ERR) & d[0];
  wire        tx_over   = err_now & is_sm & (r_addr_q == R_TXF) & (cause == C_FIFO);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      proc_q       <= 1'b0;
      imrd_q       <= 1'b0;
      r_write_q    <= 1'b0;
      r_rsvd_q     <= 1'b0;
      r_bank_q     <= 3'd0;
      r_addr_q     <= 8'd0;
      r_wdata_q    <= 16'd0;
      lr_kind_q    <= LR_NONE;
      lr_err_q     <= 1'b0;
      lr_cause_q   <= 4'd0;
      enable_q     <= 1'b0;
      restart_q    <= 1'b0;
      clrf_q       <= 1'b0;
      clr_tx_q     <= 1'b0;
      clr_rx_q     <= 1'b0;
      arm_q        <= 1'b0;
      cancel_q     <= 1'b0;
      ctrl_prof_q  <= 2'd0;
      active_q     <= 2'd0;
      err_q        <= 1'b0;
      err_cause_q  <= 4'd0;
      irq_en_q     <= 16'd0;
      pin_en_q     <= 8'd0;
      od_q         <= 8'd0;
      byp_q        <= 8'd0;
      park_en_q    <= 8'd0;
      park_val_q   <= 8'd0;
      imem_addr_q  <= 9'd0;
      imem_hi_q    <= 16'd0;
      imem_wph_q   <= 1'b0;
      imem_rph_q   <= 1'b0;
      imem_lo_q    <= 16'd0;
      tx_hi_q      <= 16'd0;
      tx_ph_q      <= 1'b0;
      rx_ph_q      <= 1'b0;
      fd_txstall_q <= 1'b0;
      fd_rxstall_q <= 1'b0;
      fd_txover_q  <= 1'b0;
      fd_rxunder_q <= 1'b0;
      fi_target_q  <= 3'd0;
      fi_trigger_q <= 3'd0;
      fi_edge_q    <= 1'b0;
      fi_src_q     <= 1'b0;
      fi_mode_q    <= 2'd0;
      fi_count_q   <= 16'd0;
      fi_delay_q   <= 16'd0;
      fi_width_q   <= 16'd0;
    end else begin
      // one-cycle pulses
      restart_q <= 1'b0;
      clrf_q    <= 1'b0;
      clr_tx_q  <= 1'b0;
      clr_rx_q  <= 1'b0;
      arm_q     <= 1'b0;
      cancel_q  <= 1'b0;

      // ---- request pipeline ----
      if (req_valid && req_ready) begin
        proc_q    <= 1'b1;
        r_write_q <= req_write;
        r_rsvd_q  <= req_rsvd;
        r_bank_q  <= req_bank;
        r_addr_q  <= req_addr;
        r_wdata_q <= req_wdata;
      end else begin
        proc_q <= 1'b0;
      end
      imrd_q <= imem_rd1;
      if (imrd_q) imem_lo_q <= imem_rdata[15:0];

      // ---- read bookkeeping: remember the response, settle it at commit ----
      if (rd_commit) lr_kind_q <= LR_NONE;
      if (rd_now) begin
        lr_kind_q  <= rkind;
        lr_err_q   <= bad;
        lr_cause_q <= cause;
      end
      if (commit_rxf && !host16) rx_ph_q <= ~rx_ph_q;
      if (commit_imem) begin
        if (imem_rph_q) begin
          imem_rph_q  <= 1'b0;
          imem_addr_q <= imem_addr_q + 9'd1;
        end else begin
          imem_rph_q  <= 1'b1;
        end
      end

      // ---- HOST_ERR (clear first, so a new error in the same cycle stays) ----
      if (err_clear) begin
        err_q       <= 1'b0;
        err_cause_q <= 4'd0;
      end
      if (err_set && (!err_q || err_clear)) begin
        err_q       <= 1'b1;
        err_cause_q <= err_cause;
      end

      // ---- FDEBUG (clear first, events in the same cycle stay) ----
      if (w_sm && r_addr_q == R_CLEAR && d[1]) begin
        fd_txstall_q <= 1'b0;
        fd_rxstall_q <= 1'b0;
        fd_txover_q  <= 1'b0;
        fd_rxunder_q <= 1'b0;
      end
      if (evt_txstall) fd_txstall_q <= 1'b1;
      if (evt_rxstall) fd_rxstall_q <= 1'b1;
      if (tx_over) fd_txover_q <= 1'b1;
      if (err_rd && lr_kind_q == LR_RXF && lr_cause_q == C_FIFO) fd_rxunder_q <= 1'b1;

      // ---- bank 4 writes ----
      // A lower half consumes the pair even when the FIFO refuses the word.
      if (tx_over && !host16) tx_ph_q <= 1'b0;
      if (w_sm) begin
        case (r_addr_q)
          R_CLEAR: begin
            clrf_q   <= d[0];
            clr_tx_q <= d[2];
            clr_rx_q <= d[3];
            if (d[2]) tx_ph_q <= 1'b0;
          end
          R_TXF: if (!host16) begin
            if (tx_ph_q) tx_ph_q <= 1'b0;
            else begin
              tx_hi_q <= d;
              tx_ph_q <= 1'b1;
            end
          end
          default: ;
        endcase
      end

      // ---- bank 7 writes ----
      if (w_gl) begin
        case (r_addr_q)
          R_CTRL: begin
            enable_q    <= d[0];
            ctrl_prof_q <= d[5:4];
            if (d[1]) begin
              restart_q <= 1'b1;
              active_q  <= d[5:4];
              tx_ph_q   <= 1'b0;
            end
          end
          R_PIN_EN:    pin_en_q <= d[7:0];
          R_PINCFG: begin
            od_q  <= d[7:0];
            byp_q <= d[15:8];
          end
          R_IRQ_EN:    irq_en_q <= d;
          R_IMEM_ADDR: begin
            imem_addr_q <= d[8:0];
            imem_wph_q  <= 1'b0;     // a new address starts a new pair
            imem_rph_q  <= 1'b0;
          end
          R_IMEM_DATA: begin
            if (imem_wph_q) begin
              imem_wph_q  <= 1'b0;
              imem_addr_q <= imem_addr_q + 9'd1;
            end else begin
              imem_hi_q  <= d;
              imem_wph_q <= 1'b1;
            end
          end
          R_PARK: begin
            park_en_q  <= d[7:0];
            park_val_q <= d[15:8];
          end
          R_FI_CFG: begin
            fi_target_q  <= d[2:0];
            fi_trigger_q <= d[5:3];
            fi_edge_q    <= d[6];
            fi_mode_q    <= d[8:7];
            fi_src_q     <= d[9];
          end
          R_FI_COUNT: fi_count_q <= d;
          R_FI_DELAY: fi_delay_q <= d;
          R_FI_WIDTH: fi_width_q <= d;
          R_FI_CTRL: begin
            cancel_q <= d[1];
            arm_q    <= d[0] & ~d[1];
          end
          default: ;
        endcase
      end

      // A fault clears ENABLE, over any write in the same cycle.
      if (faulted) enable_q <= 1'b0;
    end
  end

endmodule
