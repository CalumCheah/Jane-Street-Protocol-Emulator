// Test wrapper for sync_2ff: one instance with each RESET_VAL, sharing
// clk, rst_n and d. q1/q2 come from RESET_VAL = 0 (pins, SCK, MOSI);
// q1_hi/q2_hi from RESET_VAL = 1 (host CS_n).

`default_nettype none

module sync_2ff_tb (
    input  wire clk,
    input  wire rst_n,
    input  wire d,
    output wire q1,
    output wire q2,
    output wire q1_hi,
    output wire q2_hi
);

  sync_2ff u_lo (.clk(clk), .rst_n(rst_n), .d(d), .q1(q1), .q2(q2));

  sync_2ff #(.RESET_VAL(1'b1)) u_hi (.clk(clk), .rst_n(rst_n), .d(d), .q1(q1_hi), .q2(q2_hi));

endmodule
