// pio_imem: 512 x 32 instruction memory, one IHP single-port SRAM macro.
// Interface reference: docs/rtl-modules/pio_imem.md, ISA: docs/isa.md
//
// Synchronous read: the address is registered on a clock edge and the word
// appears one clock-to-Q later, for use during the following cycle. The SM
// drives sm_addr with its next PC, so the read costs no cycle.
//
// Port mux: the host gets the single port only in a cycle where it reads or
// writes. In every other cycle, stopped or running, the SM address is read,
// so the edge where RESTART or ENABLE takes effect registers sm_addr and the
// cycle after any host access re-reads the current PC.
//
// Nothing sits between the macro output and sm_rdata: the decode path starts
// at the macro's Q.

`default_nettype none

module pio_imem #(
    parameter int DEPTH = 512,  // words; only 512 is implemented
    parameter int AW    = 9     // log2(DEPTH)
) (
    input  wire              clk,
    input  wire              rst_n,
    // SM fetch
    input  wire [AW-1:0]     sm_addr,     // next PC, registered on this edge
    output wire [31:0]       sm_rdata,    // word at the address of the previous edge
    // Host access (register_map)
    input  wire              host_own,    // SM STOPPED or FAULTED: host may access
    input  wire              host_we,     // write pulse (second half-word arrived)
    input  wire              host_re,     // read pulse
    input  wire [AW-1:0]     host_addr,
    input  wire [31:0]       host_wdata,
    output wire [31:0]       host_rdata,  // valid only in the cycle after host_re
    input  wire              load_abort,  // ends a load in progress
    output wire [DEPTH/32-1:0] loaded     // LOADED per 32-word page
);

  localparam int PAGES = DEPTH / 32;
  localparam int PW    = AW - 5;           // page number width

  // ---- Port mux ----
  wire          host_sel = host_own & (host_we | host_re);
  wire [AW-1:0] mem_addr = host_sel ? host_addr : sm_addr;
  wire          mem_we   = host_sel & host_we;
  wire          mem_re   = ~mem_we;
  wire [31:0]   mem_rdata;

  // ---- SRAM macro ----
  generate
    if (DEPTH == 512 && AW == 9) begin : g_sram512
      RM_IHPSG13_1P_512x32_c2_bm_bist u_sram (
          .A_CLK      (clk),
          .A_MEN      (1'b1),
          .A_WEN      (mem_we),
          .A_REN      (mem_re),
          .A_ADDR     (mem_addr),
          .A_DIN      (host_wdata),
          .A_DLY      (1'b1),           // must be 1; the IHP model stops otherwise
          .A_DOUT     (mem_rdata),
          .A_BM       ({32{1'b1}}),     // write whole words
          .A_BIST_CLK (1'b0),           // BIST inactive
          .A_BIST_EN  (1'b0),
          .A_BIST_MEN (1'b0),
          .A_BIST_WEN (1'b0),
          .A_BIST_REN (1'b0),
          .A_BIST_ADDR(9'd0),
          .A_BIST_DIN (32'd0),
          .A_BIST_BM  (32'd0)
      );
    end else begin : g_unsupported
      // Only the 512 x 32 macro is wired up. The 256 x 32 timing fallback
      // is added if build step 4 picks it.
      pio_imem_depth_not_supported u_error ();
    end
  endgenerate

  assign sm_rdata   = mem_rdata;
  assign host_rdata = mem_rdata;

  // ---- LOADED tracking ----
  // A write to word 0 of a page starts a load and clears that page's LOADED
  // bit; in-order writes continue it; any other write or load_abort ends it;
  // an in-order write to word 31 sets LOADED for that page. So a reload that
  // stops part way leaves the page marked not loaded. Otherwise only reset
  // clears LOADED; a write to another word of a loaded page (a patch) keeps it.
  logic [PAGES-1:0] loaded_q;
  logic             loading_q;
  logic [PW-1:0]    page_q;   // page being loaded
  logic [4:0]       next_q;   // word expected next

  wire [PW-1:0] w_page = host_addr[AW-1:5];
  wire [4:0]    w_word = host_addr[4:0];
  wire          w_next = loading_q & ~load_abort & (w_page == page_q) & (w_word == next_q);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      loaded_q  <= '0;
      loading_q <= 1'b0;
      page_q    <= '0;
      next_q    <= 5'd0;
    end else if (mem_we) begin
      if (w_word == 5'd0) begin
        loaded_q[w_page] <= 1'b0;
        loading_q <= 1'b1;
        page_q    <= w_page;
        next_q    <= 5'd1;
      end else if (w_next) begin
        if (w_word == 5'd31) begin
          loaded_q[w_page] <= 1'b1;
          loading_q        <= 1'b0;
        end else begin
          next_q <= w_word + 5'd1;
        end
      end else begin
        loading_q <= 1'b0;
      end
    end else if (load_abort) begin
      loading_q <= 1'b0;
    end
  end

  assign loaded = loaded_q;

  // ---- Simulation checks ----
`ifndef SYNTHESIS
  always @(posedge clk) begin
    if (rst_n && (host_we || host_re) && !host_own)
      $display("%m ERROR at %0t: host IMEM access while the SM owns the port", $time);
  end
`endif

endmodule
