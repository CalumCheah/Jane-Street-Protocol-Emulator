`default_nettype none
`timescale 1ns / 1ps

/* Testbench for tt_um_pio_engine: instantiates the top level and models the
   board around the uio pins so the cocotb test (test.py) can run protocols
   end to end:
     - a pin the chip drives reads back its own level;
     - an undriven pin is pulled up (I2C-style), unless the test drives it
       (ext_en / ext_val) or it is the loopback destination, which reads the
       level of the loopback source pin (SPI MOSI -> MISO).
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  wire [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  // Board model, driven by the test
  reg [7:0] ext_en;
  reg [7:0] ext_val;
  reg       loop_en;
  reg [2:0] loop_src;
  reg [2:0] loop_dst;

  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_pad
      assign uio_in[i] = uio_oe[i] ? uio_out[i] :
                         ext_en[i] ? ext_val[i] :
                         (loop_en && loop_dst == i) ? uio_out[loop_src] : 1'b1;
    end
  endgenerate

  tt_um_pio_engine user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

endmodule
