// pio_clkdiv: 16.8 fractional clock divider producing the SM clock enable.
// Interface reference: docs/rtl-modules/pio_clkdiv.md
//
// The SM runs on average once every INT + FRAC/256 system cycles (the Pico
// SDK formula; INT = 0 means 65,536). Each period is INT or INT + 1 cycles:
// every sm_en adds FRAC to an 8-bit accumulator, and a carry out of it makes
// the next period one cycle longer. So the k-th sm_en after the first comes
// exactly k*INT + floor(k*FRAC/256) cycles after it.
//
// RESTART clears the counter and the accumulator, so sm_en is high on the
// first cycle after the restart edge (the first RUNNING cycle). While run is
// low, the counter and accumulator hold, and the phase continues on resume.

`default_nettype none

module pio_clkdiv (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,            // count only while RUNNING
    input  wire        restart_pulse,  // clear counter and accumulator
    input  wire [15:0] div_int,        // 0 means 65,536
    input  wire [7:0]  div_frac,       // fraction / 256
    output wire        sm_en           // one SM cycle
);

  logic [16:0] cnt_q;   // system cycles left before the next sm_en
  logic [7:0]  acc_q;   // fractional accumulator

  wire [16:0] int_eff = (div_int == 16'd0) ? 17'h10000 : {1'b0, div_int};
  wire [8:0]  acc_sum = {1'b0, acc_q} + {1'b0, div_frac};
  wire [16:0] reload  = int_eff - 17'd1 + {16'd0, acc_sum[8]};

  assign sm_en = run & (cnt_q == 17'd0);

  always_ff @(posedge clk) begin
    if (!rst_n || restart_pulse) begin
      cnt_q <= 17'd0;
      acc_q <= 8'd0;
    end else if (run) begin
      if (cnt_q == 17'd0) begin
        cnt_q <= reload;
        acc_q <= acc_sum[7:0];
      end else begin
        cnt_q <= cnt_q - 17'd1;
      end
    end
  end

endmodule
