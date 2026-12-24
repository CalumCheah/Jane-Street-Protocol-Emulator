// profile_regs: four stored configuration profiles, written field by field
// by the host, and the mux that presents the active one.
// Interface reference: docs/rtl-modules/profile_regs.md
// Register layout (addresses 2 to C): docs/rtl-modules/register_map.md.
// No refusal rules here: register_map decides whether a write happens, and
// range-checks the values.

`default_nettype none

module profile_regs #(
    parameter int N_PROFILES = 4   // only 4 is wired (port widths are fixed)
) (
    input  wire               clk,
    input  wire               rst_n,
    input  wire               we,
    input  wire [1:0]         wsel,
    input  wire [3:0]         waddr,
    input  wire [15:0]        wdata,
    input  wire [1:0]         rsel,
    input  wire [3:0]         raddr,
    output logic [15:0]       rdata,
    input  wire [1:0]         active_sel,
    output pio_pkg::profile_t act_cfg,
    output wire [63:0]        pages_of,
    output wire [35:0]        entry_pc_of
);

  localparam int PW = 126;  // bits in pio_pkg::profile_t

  // Register addresses within a profile bank
  localparam logic [3:0] A_ENTRY_PC    = 4'h2;
  localparam logic [3:0] A_CLKDIV_INT  = 4'h3;
  localparam logic [3:0] A_CLKDIV_FRAC = 4'h4;
  localparam logic [3:0] A_WRAP_BOTTOM = 4'h5;
  localparam logic [3:0] A_SHIFTCTRL   = 4'h6;
  localparam logic [3:0] A_PINCTRL     = 4'h7;
  localparam logic [3:0] A_PINCTRL2    = 4'h8;
  localparam logic [3:0] A_EXECCTRL2   = 4'h9;
  localparam logic [3:0] A_WRAP_TOP    = 4'hA;
  localparam logic [3:0] A_PAGES       = 4'hB;
  localparam logic [3:0] A_IDLE_PC     = 4'hC;

  if (N_PROFILES != 4) begin : g_unsupported
    profile_regs_n_profiles_must_be_4 u_error ();
  end

  // Field offsets (LSB) in the packed profile_t, MSB first in
  // docs/rtl-modules/pkg_pio_pkg.md. The next-value function works on the
  // plain vector: Yosys 0.33 cannot read struct members inside a function,
  // nor hold a struct-typed variable inside a generate block.
  localparam int B_IN_BASE   = 0;    // pins
  localparam int B_SS_COUNT  = 3;
  localparam int B_SS_BASE   = 6;
  localparam int B_SET_COUNT = 9;
  localparam int B_SET_BASE  = 13;
  localparam int B_OUT_COUNT = 16;
  localparam int B_OUT_BASE  = 20;
  localparam int B_FJOIN_RX  = 23;   // shift
  localparam int B_FJOIN_TX  = 24;
  localparam int B_OUT_DIR   = 25;
  localparam int B_IN_DIR    = 26;
  localparam int B_PULL_TH   = 27;
  localparam int B_PUSH_TH   = 32;
  localparam int B_AUTOPULL  = 37;
  localparam int B_AUTOPUSH  = 38;
  localparam int B_HOST16    = 39;   // exec
  localparam int B_STATUS_N  = 40;
  localparam int B_STAT_SEL  = 44;
  localparam int B_SIDE_DIR  = 45;
  localparam int B_SIDE_EN   = 46;
  localparam int B_JMP_PIN   = 47;
  localparam int B_WRAP_TOP  = 50;
  localparam int B_WRAP_BOT  = 59;
  localparam int B_PAGES     = 68;
  localparam int B_FRAC      = 84;
  localparam int B_INT       = 92;
  localparam int B_IDLE_PC   = 108;
  localparam int B_ENTRY_PC  = 117;

  function automatic logic [PW-1:0] prof_next(input logic [PW-1:0] p,
                                               input logic [3:0] a,
                                               input logic [15:0] d);
    logic [PW-1:0] n;
    n = p;
    case (a)
      A_ENTRY_PC:    n[B_ENTRY_PC +: 9] = d[8:0];
      A_CLKDIV_INT:  n[B_INT +: 16]     = d;
      A_CLKDIV_FRAC: n[B_FRAC +: 8]     = d[7:0];
      A_WRAP_BOTTOM: n[B_WRAP_BOT +: 9] = d[8:0];
      A_SHIFTCTRL: begin
        n[B_AUTOPUSH]       = d[0];
        n[B_AUTOPULL]       = d[1];
        n[B_IN_DIR]         = d[2];
        n[B_OUT_DIR]        = d[3];
        n[B_PUSH_TH +: 5]   = d[8:4];
        n[B_PULL_TH +: 5]   = d[13:9];
        n[B_FJOIN_TX]       = d[14];
        n[B_FJOIN_RX]       = d[15];
      end
      A_PINCTRL: begin
        n[B_OUT_BASE +: 3]  = d[2:0];
        n[B_OUT_COUNT +: 4] = d[6:3];
        n[B_SET_BASE +: 3]  = d[9:7];
        n[B_SET_COUNT +: 4] = d[13:10];
      end
      A_PINCTRL2: begin
        n[B_SS_BASE +: 3]   = d[2:0];
        n[B_SS_COUNT +: 3]  = d[5:3];
        n[B_IN_BASE +: 3]   = d[8:6];
      end
      A_EXECCTRL2: begin
        n[B_SIDE_EN]        = d[0];
        n[B_SIDE_DIR]       = d[1];
        n[B_STAT_SEL]       = d[2];
        n[B_STATUS_N +: 4]  = d[6:3];
        n[B_HOST16]         = d[7];
        n[B_JMP_PIN +: 3]   = d[10:8];
      end
      A_WRAP_TOP:    n[B_WRAP_TOP +: 9] = d[8:0];
      A_PAGES:       n[B_PAGES +: 16]   = d;
      A_IDLE_PC:     n[B_IDLE_PC +: 9]  = d[8:0];
      default: ;
    endcase
    prof_next = n;
  endfunction

  // All profiles, profile i at [PW*i +: PW].
  logic [4*PW-1:0] all_q;

  for (genvar i = 0; i < 4; i = i + 1) begin : g_prof
    always_ff @(posedge clk) begin
      if (!rst_n)
        all_q[PW*i +: PW] <= pio_pkg::profile_reset();
      else if (we && wsel == i[1:0])
        all_q[PW*i +: PW] <= prof_next(all_q[PW*i +: PW], waddr, wdata);
    end
  end

  for (genvar i = 0; i < 4; i = i + 1) begin : g_out
    assign pages_of[16*i +: 16]  = all_q[PW*i + B_PAGES +: 16];
    assign entry_pc_of[9*i +: 9] = all_q[PW*i + B_ENTRY_PC +: 9];
  end

  // Active profile.
  assign act_cfg = all_q[PW*active_sel +: PW];

  // Readback, combinational, in the write layout (undefined bits read 0).
  // Sliced from the flat vector: Icarus 12 misreads nested struct members
  // inside a concatenation.
  wire [PW-1:0] rp = all_q[PW*rsel +: PW];

  wire [15:0] r_shift = {rp[B_FJOIN_RX], rp[B_FJOIN_TX], rp[B_PULL_TH +: 5],
                         rp[B_PUSH_TH +: 5], rp[B_OUT_DIR], rp[B_IN_DIR],
                         rp[B_AUTOPULL], rp[B_AUTOPUSH]};
  wire [15:0] r_pins  = {2'd0, rp[B_SET_COUNT +: 4], rp[B_SET_BASE +: 3],
                         rp[B_OUT_COUNT +: 4], rp[B_OUT_BASE +: 3]};
  wire [15:0] r_pins2 = {7'd0, rp[B_IN_BASE +: 3], rp[B_SS_COUNT +: 3], rp[B_SS_BASE +: 3]};
  wire [15:0] r_exec2 = {5'd0, rp[B_JMP_PIN +: 3], rp[B_HOST16], rp[B_STATUS_N +: 4],
                         rp[B_STAT_SEL], rp[B_SIDE_DIR], rp[B_SIDE_EN]};
  wire [15:0] r_entry = {7'd0, rp[B_ENTRY_PC +: 9]};
  wire [15:0] r_int   = rp[B_INT +: 16];
  wire [15:0] r_frac  = {8'd0, rp[B_FRAC +: 8]};
  wire [15:0] r_wbot  = {7'd0, rp[B_WRAP_BOT +: 9]};
  wire [15:0] r_wtop  = {7'd0, rp[B_WRAP_TOP +: 9]};
  wire [15:0] r_pages = rp[B_PAGES +: 16];
  wire [15:0] r_idle  = {7'd0, rp[B_IDLE_PC +: 9]};

  always_comb begin
    case (raddr)
      A_ENTRY_PC:    rdata = r_entry;
      A_CLKDIV_INT:  rdata = r_int;
      A_CLKDIV_FRAC: rdata = r_frac;
      A_WRAP_BOTTOM: rdata = r_wbot;
      A_SHIFTCTRL:   rdata = r_shift;
      A_PINCTRL:     rdata = r_pins;
      A_PINCTRL2:    rdata = r_pins2;
      A_EXECCTRL2:   rdata = r_exec2;
      A_WRAP_TOP:    rdata = r_wtop;
      A_PAGES:       rdata = r_pages;
      A_IDLE_PC:     rdata = r_idle;
      default:       rdata = 16'd0;
    endcase
  end

endmodule
