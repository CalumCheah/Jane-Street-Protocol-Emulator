// reset_sync: turns the raw Tiny Tapeout reset into the design reset.
// Interface reference: docs/rtl-modules/reset_sync.md
//
// Asynchronous assert, synchronous release: rst_n_out falls as soon as
// rst_n_in falls (no clock needed) and rises on the second clk edge after
// rst_n_in rises, so every flop in the design leaves reset on the same edge.
// This is the one place in the design that uses an asynchronous clear; every
// other module uses rst_n_out as a synchronous reset.

`default_nettype none

module reset_sync (
    input  wire clk,
    input  wire rst_n_in,   // raw reset, asynchronous, active low
    output wire rst_n_out   // synchronized reset, active low
);

  (* keep *) reg meta_q;  // first stage, D tied to 1
  (* keep *) reg sync_q;  // second stage, drives rst_n_out

  always @(posedge clk or negedge rst_n_in) begin
    if (!rst_n_in) begin
      meta_q <= 1'b0;
      sync_q <= 1'b0;
    end else begin
      meta_q <= 1'b1;
      sync_q <= meta_q;
    end
  end

  assign rst_n_out = sync_q;

endmodule
