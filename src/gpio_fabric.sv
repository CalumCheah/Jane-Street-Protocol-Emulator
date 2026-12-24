// gpio_fabric: the only module that drives uio.
// Interface reference: docs/rtl-modules/gpio_fabric.md
//
// Per pin, each stage can only restrict or modify the one before it:
//   1 pin enable, 2 open-drain map, 3 fault injector, 4 park and state
//   gating, 5 one pad register.
// Two safety rules hold by construction: a pin outside PIN_EN is never
// driven (every stage's oe is a subset of pin_en), and an open-drain pin is
// never driven high (every stage drives val 0 on an open-drain pin).
// Inputs return through sync_2ff, with a per-pin bypass of the second stage.

`default_nettype none

module gpio_fabric (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] out_d,
    input  wire [7:0] dir_d,
    input  wire       sm_running,
    input  wire [7:0] pin_en,
    input  wire [7:0] od_mask,
    input  wire [7:0] sync_bypass,
    input  wire [7:0] park_en,
    input  wire [7:0] park_val,
    input  wire       fi_active_d,
    input  wire [2:0] fi_target,
    input  wire [1:0] fi_mode,
    input  wire       ena,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    output wire [7:0] pins_in
);

  localparam logic [1:0] FI_LOW     = 2'd0;
  localparam logic [1:0] FI_HIGH    = 2'd1;
  localparam logic [1:0] FI_RELEASE = 2'd2;
  localparam logic [1:0] FI_INVERT  = 2'd3;

  // 1. Pin enable
  wire [7:0] oe1  = dir_d & pin_en;
  wire [7:0] val1 = out_d;

  // 2. Open-drain: a 1 becomes released, a 0 is driven low.
  wire [7:0] oe2  = oe1 & ~(od_mask & val1);
  wire [7:0] val2 = val1 & ~od_mask;

  // 3. Fault injector, on the target pin while active.
  wire [7:0] fi_pin = fi_active_d ? (8'h01 << fi_target) : 8'h00;
  logic [7:0] fi_oe, fi_val;
  always_comb begin
    case (fi_mode)
      FI_LOW: begin                 // drive 0
        fi_oe  = pin_en;
        fi_val = 8'h00;
      end
      FI_HIGH: begin                // drive 1; open-drain: release
        fi_oe  = pin_en & ~od_mask;
        fi_val = ~od_mask;
      end
      FI_RELEASE: begin
        fi_oe  = 8'h00;
        fi_val = 8'h00;
      end
      default: begin                // FI_INVERT: released stays released;
        // push-pull: flip the level; open-drain: low <-> released
        fi_oe  = (oe2 & ~od_mask) | (oe1 & val1 & od_mask);
        fi_val = ~val2 & ~od_mask;
      end
    endcase
  end
  wire [7:0] oe3  = (fi_pin & fi_oe)  | (~fi_pin & oe2);
  wire [7:0] val3 = (fi_pin & fi_val) | (~fi_pin & val2);

  // 4. Park and state: not running, enabled pins show their park levels.
  wire [7:0] park_oe  = pin_en & park_en & ~(od_mask & park_val);
  wire [7:0] park_out = park_val & ~od_mask;
  wire [7:0] oe4  = sm_running ? oe3  : park_oe;
  wire [7:0] val4 = sm_running ? val3 : park_out;

  // 5. Pad register, reset to released.
  logic [7:0] pad_oe_q, pad_out_q;
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      pad_oe_q  <= 8'h00;
      pad_out_q <= 8'h00;
    end else begin
      pad_oe_q  <= oe4;
      pad_out_q <= val4;
    end
  end

  assign uio_oe  = pad_oe_q & {8{ena}};
  assign uio_out = pad_out_q;

  // Inputs: two-flop synchronizers, second stage optionally bypassed.
  for (genvar i = 0; i < 8; i = i + 1) begin : g_pin
    wire q1, q2;
    sync_2ff u_sync (
        .clk(clk), .rst_n(rst_n), .d(uio_in[i]), .q1(q1), .q2(q2)
    );
    assign pins_in[i] = sync_bypass[i] ? q1 : q2;
  end

endmodule
