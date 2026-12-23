// OUT and DIR latches. The fabric samples their next values on the same
// edge that commits them here. See docs/rtl-modules/pio_pin_latch.md.
//
// Priority: reset, then RESTART (load park levels), then per pin: a pin
// outside PIN_EN holds its park level (so a pin added to PIN_EN starts at
// park), else side-set wins over an OUT/SET/MOV write to the same latch.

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
    output logic [7:0] out_d,
    output logic [7:0] dir_d,
    output logic [7:0] out_q,
    output logic [7:0] dir_q
);

  wire [7:0] ss_write = pin_en & ss_we;
  wire [7:0] pw_write = pin_en & pw_we;

  always_comb begin
    if (!rst_n) begin
      out_d = '0;
      dir_d = '0;
    end else if (restart_park) begin
      out_d = park_val;
      dir_d = park_en;
    end else begin
      out_d = out_q;
      dir_d = dir_q;

      // Side-set only takes priority on the latch it targets.
      for (int pin = 0; pin < 8; pin = pin + 1) begin
        if (!pin_en[pin]) begin
          out_d[pin] = park_val[pin];
          dir_d[pin] = park_en[pin];
        end else if (ss_write[pin] && !ss_dir)
          out_d[pin] = ss_val[pin];
        else if (pw_write[pin] && !pw_dir)
          out_d[pin] = pw_val[pin];

        if (!pin_en[pin])
          ;  // park level, set above
        else if (ss_write[pin] && ss_dir)
          dir_d[pin] = ss_val[pin];
        else if (pw_write[pin] && pw_dir)
          dir_d[pin] = pw_val[pin];
      end
    end
  end

  always_ff @(posedge clk) begin
    out_q <= out_d;
    dir_q <= dir_d;
  end

endmodule
