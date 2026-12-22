// OUT and DIR latches. The fabric samples their next values on the same
// edge that commits them here. See docs/rtl-modules/pio_pin_latch.md.

`default_nettype none

module pio_pin_latch (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        restart_park,
    input  wire [7:0]  pin_en,
    input  wire [7:0]  park_en,
    input  wire [7:0]  park_val,
    input  wire [7:0]  ss_we,
    input  wire [7:0]  ss_val,
    input  wire        ss_dir,
    input  wire [7:0]  pw_we,
    input  wire [7:0]  pw_val,
    input  wire        pw_dir,
    output wire [7:0]  out_d,
    output wire [7:0]  dir_d,
    output logic [7:0] out_q,
    output logic [7:0] dir_q
);

  for (genvar pin = 0; pin < 8; pin = pin + 1) begin : g_pin
    wire ss_write = pin_en[pin] & ss_we[pin];
    wire pw_write = pin_en[pin] & pw_we[pin];

    // The fabric and these registers see the same reset and restart values.
    // Side-set only takes priority on the latch it targets.
    assign out_d[pin] = !rst_n                  ? 1'b0          :
                       restart_park           ? park_val[pin] :
                       (ss_write && !ss_dir)  ? ss_val[pin]   :
                       (pw_write && !pw_dir)  ? pw_val[pin]   : out_q[pin];
    assign dir_d[pin] = !rst_n                  ? 1'b0          :
                       restart_park           ? park_en[pin]  :
                       (ss_write && ss_dir)   ? ss_val[pin]   :
                       (pw_write && pw_dir)   ? pw_val[pin]   : dir_q[pin];
  end

  always_ff @(posedge clk) begin
    out_q <= out_d;
    dir_q <= dir_d;
  end

endmodule
