// sync_2ff: two-flop synchronizer for one asynchronous input bit.
// Interface reference: docs/rtl-modules/sync_2ff.md
//
// Both stages are outputs so gpio_fabric can bypass the second stage per pin
// (SYNC_BYPASS). Latency: an edge at d is seen on q1 after 1 to 2 clk edges
// and on q2 after 2 to 3.
//
// RESET_VAL is the idle level of the input, so leaving reset shows no edge:
// 0 for pins, SCK and MOSI; 1 for the active-low host CS_n.
//
// Reset exception: these two flops use rst_n asynchronously, not as a
// synchronous reset like the rest of the design. A synchronous reset would put
// a gate in front of stage 2's D input, cutting into the time a metastable
// stage 1 has to settle; the flop's own clear or set pin keeps the path between the
// stages a bare wire. rst_n comes from reset_sync, so its release is already
// synchronous to clk.

`default_nettype none

module sync_2ff #(
    parameter [0:0] RESET_VAL = 1'b0  // both stages in reset
) (
    input  wire clk,
    input  wire rst_n,  // from reset_sync, active low
    input  wire d,      // asynchronous input
    output wire q1,     // first stage (bypass path)
    output wire q2      // second stage, synchronized output
);

  (* keep *) reg q1_q;
  (* keep *) reg q2_q;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      q1_q <= RESET_VAL;
      q2_q <= RESET_VAL;
    end else begin
      q1_q <= d;
      q2_q <= q1_q;
    end
  end

  assign q1 = q1_q;
  assign q2 = q2_q;

endmodule
