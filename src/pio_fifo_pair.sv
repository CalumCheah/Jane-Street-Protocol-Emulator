// pio_fifo_pair: TX (host to SM) and RX (SM to host) FIFOs sharing one pool
// of 2 x FIFO_DEPTH 32-bit entries. Synchronous, both sides in clk.
// Interface reference: docs/rtl-modules/pio_fifo_pair.md
//
// Pool layout: TX uses entries [0, FIFO_DEPTH), RX uses [FIFO_DEPTH, 2 x
// FIFO_DEPTH). Joined, one direction gets the whole pool and the other has
// depth 0, so it reads as both full and empty. With both join
// bits set, both FIFOs have depth 0.
//
// Every RESTART latches the join setting and flushes both FIFOs, so every
// run starts with empty FIFOs. clear_tx / clear_rx empty one FIFO.
//
// Transfer rules, judged on the count at the start of the cycle:
//   push succeeds when count < depth, pop succeeds when count > 0.
//   Full with push and pop together: the pop succeeds, the push does not.
//   Empty with push and pop together: the push succeeds, the pop does not
//   (no pass-through). Otherwise both succeed.
// A clear or flush in the same cycle wins over pushes and pops.

`default_nettype none

module pio_fifo_pair #(
    parameter int FIFO_DEPTH = 4   // entries per direction when not joined
) (
    input  wire        clk,
    input  wire        rst_n,
    // Configuration
    input  wire        join_tx,        // TX takes the whole pool; RX depth 0
    input  wire        join_rx,        // RX takes the whole pool; TX depth 0
    input  wire        restart_pulse,  // latch join setting, flush both
    input  wire        clear_tx,       // empty TX
    input  wire        clear_rx,       // empty RX
    // Host side
    input  wire        host_push,
    input  wire [31:0] host_wdata,
    output wire        tx_full,
    input  wire        host_pop,
    output wire [31:0] rx_head,
    output wire        rx_empty,
    // SM side
    input  wire        sm_pop,
    output wire [31:0] tx_head,
    output wire        tx_empty,
    input  wire        sm_push,
    input  wire [31:0] sm_wdata,
    output wire        rx_full,
    // Levels
    output wire [3:0]  tx_level,       // 0 to 8
    output wire [3:0]  rx_level        // 0 to 8
);

  localparam int POOL = 2 * FIFO_DEPTH;
  localparam int PW   = $clog2(POOL);         // pool index width
  localparam int CW   = $clog2(POOL + 1);     // count width

  // Level ports are 4 bits and pointers wrap with a mask: FIFO_DEPTH must be
  // a power of two and at most 4 until those ports are widened.
  generate
    if (!(FIFO_DEPTH == 1 || FIFO_DEPTH == 2 || FIFO_DEPTH == 4)) begin : g_unsupported
      pio_fifo_pair_depth_not_supported u_error ();
    end
  endgenerate

  // ---- Latched join setting ----
  logic jtx_q, jrx_q;
  wire  flush = restart_pulse;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      jtx_q <= 1'b0;
      jrx_q <= 1'b0;
    end else if (restart_pulse) begin
      jtx_q <= join_tx;
      jrx_q <= join_rx;
    end
  end

  // Depth, index mask and base of each FIFO for the latched setting.
  wire [CW-1:0] tx_depth = jrx_q ? CW'(0) : (jtx_q ? CW'(POOL) : CW'(FIFO_DEPTH));
  wire [CW-1:0] rx_depth = jtx_q ? CW'(0) : (jrx_q ? CW'(POOL) : CW'(FIFO_DEPTH));
  wire [PW-1:0] tx_mask  = jtx_q ? PW'(POOL - 1) : PW'(FIFO_DEPTH - 1);
  wire [PW-1:0] rx_mask  = jrx_q ? PW'(POOL - 1) : PW'(FIFO_DEPTH - 1);
  wire [PW-1:0] rx_base  = jrx_q ? PW'(0) : PW'(FIFO_DEPTH);

  // ---- State ----
  logic [POOL*32-1:0] pool_q;   // entry i is pool_q[i*32 +: 32] (flat: Yosys 0.33 has no 2-D packed arrays)
  logic [PW-1:0] tx_rd_q, tx_wr_q, rx_rd_q, rx_wr_q;  // offsets within each region
  logic [CW-1:0] tx_cnt_q, rx_cnt_q;
  // PROTOTYPE: an SM push reserves its slot now; sm_wdata arrives next cycle.
  logic          wpend_q;
  logic [PW-1:0] wslot_q;

  wire tx_push_ok = host_push & (tx_cnt_q < tx_depth);
  wire tx_pop_ok  = sm_pop    & (tx_cnt_q != '0);
  wire rx_push_ok = sm_push   & (rx_cnt_q < rx_depth);
  wire rx_pop_ok  = host_pop  & (rx_cnt_q != '0);
  wire tx_reset   = clear_tx | flush;
  wire rx_reset   = clear_rx | flush;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      pool_q   <= '0;
      tx_rd_q  <= '0;
      tx_wr_q  <= '0;
      tx_cnt_q <= '0;
      rx_rd_q  <= '0;
      rx_wr_q  <= '0;
      rx_cnt_q <= '0;
      wpend_q  <= 1'b0;
      wslot_q  <= '0;
    end else begin
      wpend_q <= 1'b0;
      if (wpend_q && !rx_reset)
        pool_q[wslot_q*32 +: 32] <= sm_wdata;
      // TX
      if (tx_reset) begin
        tx_rd_q  <= '0;
        tx_wr_q  <= '0;
        tx_cnt_q <= '0;
      end else begin
        if (tx_push_ok) begin
          pool_q[tx_wr_q*32 +: 32] <= host_wdata;        // TX base is 0
          tx_wr_q         <= (tx_wr_q + PW'(1)) & tx_mask;
        end
        if (tx_pop_ok)
          tx_rd_q <= (tx_rd_q + PW'(1)) & tx_mask;
        tx_cnt_q <= tx_cnt_q + CW'(tx_push_ok) - CW'(tx_pop_ok);
      end
      // RX
      if (rx_reset) begin
        rx_rd_q  <= '0;
        rx_wr_q  <= '0;
        rx_cnt_q <= '0;
      end else begin
        if (rx_push_ok) begin
          wpend_q <= 1'b1;
          wslot_q <= rx_base | rx_wr_q;
          rx_wr_q                   <= (rx_wr_q + PW'(1)) & rx_mask;
        end
        if (rx_pop_ok)
          rx_rd_q <= (rx_rd_q + PW'(1)) & rx_mask;
        rx_cnt_q <= rx_cnt_q + CW'(rx_push_ok) - CW'(rx_pop_ok);
      end
    end
  end

  // ---- Outputs ----
  assign tx_head  = pool_q[tx_rd_q*32 +: 32];
  assign rx_head  = (wpend_q && wslot_q == (rx_base | rx_rd_q)) ? sm_wdata
                                                               : pool_q[(rx_base | rx_rd_q)*32 +: 32];
  assign tx_empty = (tx_cnt_q == '0);
  assign rx_empty = (rx_cnt_q == '0);
  assign tx_full  = (tx_cnt_q >= tx_depth);
  assign rx_full  = (rx_cnt_q >= rx_depth);
  assign tx_level = 4'(tx_cnt_q);
  assign rx_level = 4'(rx_cnt_q);

endmodule
