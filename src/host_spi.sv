// host_spi: serial side of the host link. SPI mode 0, MSB first, SCK at most
// clk / 12, oversampled by clk (SCK is never a clock).
// Interface reference: docs/rtl-modules/host_spi.md
//
// Frame: a 16-bit header ([15] 1 read / 0 write, [14:12] bank, [11:8] must
// be 0, [7:0] register), then 16-bit words. Write: each word is requested
// after its 16th bit. Read: the first word is requested after the header,
// during the 16 dummy bits; each later word after the previous word's 16th
// bit (a look-ahead: its first bit is due on MISO half an SCK period later,
// before the host shows whether it will keep reading). A read only looks;
// rd_commit marks the 16th bit of a read word clocked by the host, refused
// or not, so register_map can finalize it or record its refusal. A
// look-ahead the host never clocks leaves no trace.

`default_nettype none

module host_spi (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        spi_sck,
    input  wire        spi_mosi,
    input  wire        spi_cs_n,
    output wire        spi_miso,
    output wire        req_valid,
    input  wire        req_ready,
    output wire        req_write,
    output wire [2:0]  req_bank,
    output wire [7:0]  req_addr,
    output wire        req_rsvd,
    output wire [15:0] req_wdata,
    input  wire        rsp_valid,
    input  wire [15:0] rsp_rdata,
    input  wire        rsp_error,
    output wire        rd_commit,
    output wire        partial_error
);

  // ---- Synchronizers (CS_n idles high, so it resets to 1) ----
  wire sck_s, mosi_s, cs_n_s;
  wire sck_q1_unused, mosi_q1_unused, cs_q1_unused;

  sync_2ff #(.RESET_VAL(1'b0)) u_sync_sck (
      .clk(clk), .rst_n(rst_n), .d(spi_sck), .q1(sck_q1_unused), .q2(sck_s));
  sync_2ff #(.RESET_VAL(1'b0)) u_sync_mosi (
      .clk(clk), .rst_n(rst_n), .d(spi_mosi), .q1(mosi_q1_unused), .q2(mosi_s));
  sync_2ff #(.RESET_VAL(1'b1)) u_sync_cs (
      .clk(clk), .rst_n(rst_n), .d(spi_cs_n), .q1(cs_q1_unused), .q2(cs_n_s));

  // ---- Edge detection ----
  logic sck_prev_q, cs_prev_q;
  wire  in_frame = ~cs_n_s;
  wire  sck_rise = in_frame & sck_s & ~sck_prev_q;
  wire  sck_fall = in_frame & ~sck_s & sck_prev_q;
  wire  cs_rise  = cs_n_s & ~cs_prev_q;

  // ---- Frame state ----
  typedef enum logic [1:0] {
    PH_HDR   = 2'd0,   // receiving the header
    PH_WDATA = 2'd1,   // write frame: data words
    PH_DUMMY = 2'd2,   // read frame: 16 dummy bits
    PH_RDATA = 2'd3    // read frame: data words
  } phase_e;

  logic [1:0]  phase_q;
  logic [3:0]  bit_q;       // bits of the current word received so far
  logic [14:0] rx_sr_q;     // MOSI bits of the current word
  wire  [15:0] word = {rx_sr_q, mosi_s};   // complete on the 16th rise
  wire         word_end = sck_rise & (bit_q == 4'd15);

  logic        hdr_read_q, hdr_rsvd_q;
  logic [2:0]  hdr_bank_q;
  logic [7:0]  hdr_addr_q;

  // ---- Request ----
  logic        req_valid_q, req_write_q;
  logic [15:0] req_wdata_q;
  logic [15:0] rbuf_q;      // response data for the next read word
  logic        rerr_q;      // that read was refused

  // ---- MISO ----
  logic        miso_q;
  logic [15:0] tx_sr_q;
  logic        load_q;      // next falling edge starts a read data word

  logic        commit_q, partial_q;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sck_prev_q  <= 1'b0;
      cs_prev_q   <= 1'b1;
      phase_q     <= PH_HDR;
      bit_q       <= 4'd0;
      rx_sr_q     <= 15'd0;
      hdr_read_q  <= 1'b0;
      hdr_rsvd_q  <= 1'b0;
      hdr_bank_q  <= 3'd0;
      hdr_addr_q  <= 8'd0;
      req_valid_q <= 1'b0;
      req_write_q <= 1'b0;
      req_wdata_q <= 16'd0;
      rbuf_q      <= 16'd0;
      rerr_q      <= 1'b0;
      miso_q      <= 1'b0;
      tx_sr_q     <= 16'd0;
      load_q      <= 1'b0;
      commit_q    <= 1'b0;
      partial_q   <= 1'b0;
    end else begin
      sck_prev_q <= sck_s;
      cs_prev_q  <= cs_n_s;
      commit_q   <= 1'b0;
      partial_q  <= 1'b0;

      // Handshake: hold the request until accepted; keep the response.
      if (req_valid_q && req_ready) req_valid_q <= 1'b0;
      if (rsp_valid) begin
        rbuf_q <= rsp_rdata;
        rerr_q <= rsp_error;
      end

      if (!in_frame) begin
        // Between frames: reset framing; CS_n rising mid-word is an error.
        if (cs_rise && bit_q != 4'd0) partial_q <= 1'b1;
        phase_q <= PH_HDR;
        bit_q   <= 4'd0;
        miso_q  <= 1'b0;
        tx_sr_q <= 16'd0;
        load_q  <= 1'b0;
      end else begin
        if (sck_rise) begin
          rx_sr_q <= word[14:0];
          bit_q   <= bit_q + 4'd1;
        end

        if (word_end) begin
          case (phase_q)
            PH_HDR: begin
              hdr_read_q <= word[15];
              hdr_bank_q <= word[14:12];
              hdr_rsvd_q <= (word[11:8] != 4'd0);
              hdr_addr_q <= word[7:0];
              if (word[15]) begin
                phase_q     <= PH_DUMMY;
                req_valid_q <= 1'b1;       // first read word
                req_write_q <= 1'b0;
              end else begin
                phase_q <= PH_WDATA;
              end
            end
            PH_WDATA: begin
              req_valid_q <= 1'b1;
              req_write_q <= 1'b1;
              req_wdata_q <= word;
            end
            PH_DUMMY: begin
              phase_q <= PH_RDATA;
              load_q  <= 1'b1;
            end
            default: begin                 // PH_RDATA: word clocked out
              commit_q    <= 1'b1;
              req_valid_q <= 1'b1;         // look-ahead for the next word
              req_write_q <= 1'b0;
              load_q      <= 1'b1;
            end
          endcase
        end

        // MISO changes on falling edges; a refused read shifts out zeros.
        if (sck_fall) begin
          if (load_q) begin
            tx_sr_q <= {(rerr_q ? 15'd0 : rbuf_q[14:0]), 1'b0};
            miso_q  <= rerr_q ? 1'b0 : rbuf_q[15];
            load_q  <= 1'b0;
          end else begin
            miso_q  <= tx_sr_q[15];
            tx_sr_q <= {tx_sr_q[14:0], 1'b0};
          end
        end
      end
    end
  end

  assign spi_miso      = miso_q;
  assign req_valid     = req_valid_q;
  assign req_write     = req_write_q;
  assign req_bank      = hdr_bank_q;
  assign req_addr      = hdr_addr_q;
  assign req_rsvd      = hdr_rsvd_q;
  assign req_wdata     = req_wdata_q;
  assign rd_commit     = commit_q;
  assign partial_error = partial_q;

endmodule
