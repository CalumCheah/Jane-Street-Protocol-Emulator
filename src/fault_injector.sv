// fault_injector: counts trigger events, waits, then raises `active` for a
// set number of cycles. It never drives a pin; gpio_fabric applies the mode.
// Interface reference: docs/rtl-modules/fault_injector.md
//
// Events (only while the SM runs): edges on cfg.trigger (rising or falling),
// or, with cfg.trig_src = 1, EXT FITRIG pulses, registered here first so
// FITRIG stays off the SRAM-to-pad path. Let T be the cycle in which the
// COUNT-th event is seen. active_d is high in cycles T + DELAY to
// T + DELAY + WIDTH - 1, and the fabric's pad register applies it one edge
// later. That gives the documented latencies: an edge of our own reaches
// pins_in 2 cycles after its commit edge, so the pads are disturbed
// DELAY + 3 cycles after it; a FITRIG is seen one cycle after its commit
// edge (registered), so DELAY + 1.
//
// arm_pulse is always legal here (register_map checks it); cancel wins.
// Leaving RUNNING aborts to idle; arming while stopped waits for RUNNING.

`default_nettype none

module fault_injector (
    input  wire              clk,
    input  wire              rst_n,
    input  pio_pkg::fi_cfg_t cfg,
    input  wire              ext_trig_pulse,
    input  wire              arm_pulse,
    input  wire              cancel_pulse,
    input  wire [7:0]        pins_in,
    input  wire              sm_running,
    output wire              active_d,
    output wire              active_q,
    output wire [1:0]        state,
    output wire              busy
);

  typedef enum logic [2:0] {
    S_IDLE   = 3'd0,
    S_ARMED  = 3'd1,   // counting events
    S_WAIT   = 3'd2,   // DELAY countdown
    S_ACTIVE = 3'd3,   // disturbance
    S_DONE   = 3'd4
  } st_e;

  logic [2:0]  st_q;
  logic [15:0] cnt_q;    // events seen
  logic [15:0] tmr_q;    // cycles left in WAIT or ACTIVE
  logic        trig_q;   // registered FITRIG
  logic        pin_q;    // trigger pin, previous cycle
  logic        run_q;    // sm_running, previous cycle
  logic        act_q;

  wire [15:0] count    = cfg.count;
  wire [15:0] delay    = cfg.delay;
  wire [15:0] width    = cfg.width;
  wire [2:0]  trig_pin = cfg.trigger;

  wire pin     = pins_in[trig_pin];
  wire edge_ev = cfg.edge_rising ? (pin & ~pin_q) : (~pin & pin_q);
  wire evt     = sm_running & (cfg.trig_src ? trig_q : edge_ev);
  wire leave   = run_q & ~sm_running;

  wire fire     = (st_q == S_ARMED) & evt & (cnt_q + 16'd1 == count);
  wire wait_end = (st_q == S_WAIT) & (tmr_q == 16'd1);
  // The disturbance starts in the cycle of the COUNT-th event when DELAY is
  // 0, else in the last WAIT cycle; it lasts WIDTH cycles in all.
  wire start    = (fire & (delay == 16'd0)) | wait_end;
  wire hold     = ~cancel_pulse & ~arm_pulse & sm_running;

  assign active_d = hold & (start | (st_q == S_ACTIVE));
  assign active_q = act_q;
  assign busy     = (st_q == S_ARMED) | (st_q == S_WAIT) | (st_q == S_ACTIVE);
  assign state    = (st_q == S_IDLE)  ? 2'd0 :
                    (st_q == S_ARMED) ? 2'd1 :
                    (st_q == S_DONE)  ? 2'd3 : 2'd2;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      st_q   <= S_IDLE;
      cnt_q  <= 16'd0;
      tmr_q  <= 16'd0;
      trig_q <= 1'b0;
      pin_q  <= 1'b0;
      run_q  <= 1'b0;
      act_q  <= 1'b0;
    end else begin
      trig_q <= ext_trig_pulse;
      pin_q  <= pin;
      run_q  <= sm_running;
      act_q  <= active_d;

      if (cancel_pulse) begin
        st_q <= S_IDLE;
      end else if (arm_pulse) begin
        st_q  <= S_ARMED;
        cnt_q <= 16'd0;
      end else if (leave && busy) begin
        st_q <= S_IDLE;
      end else begin
        case (st_q)
          S_ARMED: if (evt) begin
            if (fire) begin
              if (delay != 16'd0) begin
                st_q  <= S_WAIT;
                tmr_q <= delay;
              end else if (width == 16'd1) begin
                st_q  <= S_DONE;
              end else begin
                st_q  <= S_ACTIVE;
                tmr_q <= width - 16'd1;
              end
            end else begin
              cnt_q <= cnt_q + 16'd1;
            end
          end
          S_WAIT: begin
            if (wait_end) begin
              if (width == 16'd1) st_q <= S_DONE;
              else begin
                st_q  <= S_ACTIVE;
                tmr_q <= width - 16'd1;
              end
            end else begin
              tmr_q <= tmr_q - 16'd1;
            end
          end
          S_ACTIVE: begin
            if (tmr_q == 16'd1) st_q <= S_DONE;
            else                tmr_q <= tmr_q - 16'd1;
          end
          default: ;
        endcase
      end
    end
  end

endmodule
