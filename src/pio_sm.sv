// pio_sm: single-stage PIO-inspired core (ISA v4, docs/isa.md).
// Interface reference: docs/rtl-modules/pio_sm.md
//
// One instruction per SM cycle, 1 + delay cycles each. The instruction
// memory is a synchronous SRAM: fetch_addr is the next PC, registered by the
// SRAM on the edge that ends this cycle, so the word for the next cycle is
// ready without a bubble. The SRAM word goes straight into decode (there is
// no EXEC latch). Pin writes leave here as rotated 8-bit masks; PIN_EN, park
// and pad logic live in pio_pin_latch and gpio_fabric.
//
// Sections, in the order of one instruction's life:
//   1 issue, 2 decode, 3 side-set and delay split, 4 stall check,
//   5 execute, 6 next PC and fetch address, 7 state registers.

`default_nettype none

module pio_sm (
    input  wire               clk,
    input  wire               rst_n,
    input  wire               sm_en,
    input  wire               enable,
    input  wire               restart_pulse,
    input  wire               clear_fault_pulse,
    input  pio_pkg::profile_t cfg,
    output wire [8:0]         pc,
    output wire [8:0]         fetch_addr,
    input  wire [31:0]        instr,
    input  wire [7:0]         pins_in,
    input  wire               tx_empty,
    input  wire [31:0]        tx_head,
    output wire               tx_pop,
    input  wire               rx_full,
    output wire               rx_push,
    output wire [31:0]        rx_wdata,
    input  wire [3:0]         tx_level,
    input  wire [3:0]         rx_level,
    output wire [7:0]         ss_we,
    output wire [7:0]         ss_val,
    output wire               ss_dir,
    output wire [7:0]         pw_we,
    output wire [7:0]         pw_val,
    output wire               pw_dir,
    output wire               restart_park,
    output wire [1:0]         state,
    output wire [1:0]         fault_cause,
    output wire               running,
    output wire               stalled,
    output wire               idle,
    output wire               evt_txstall,
    output wire               evt_rxstall,
    output wire               fi_trig_pulse
);

  // ---- Architectural state (registered in section 7) ----
  logic [1:0]  state_q;
  logic [1:0]  fault_cause_q;  // pio_pkg::fault_cause_e
  logic [8:0]  pc_q;
  logic [31:0] x_q, y_q, isr_q, osr_q;
  logic [5:0]  isr_cnt_q;      // bits shifted in, 0 to 32
  logic [5:0]  osr_cnt_q;      // bits shifted out, 0 to 32 (32 = exhausted)
  logic [8:0]  delay_q;        // delay cycles left
  logic [31:0] crc_q, poly_q;  // EXT CRC unit
  logic        in_last_q;      // last bit IN shifted in (CRC bit source 10)

  // ---- PROTOTYPE: retimed state ----
  // OSR is stored unshifted; its value is osr_q shifted by osr_cnt_q.
  logic        osr_dir_q;      // OUT shift direction captured when the OSR was loaded
  // A committed IN is merged into the ISR from flops in the next cycle.
  logic        ip_v_q, ip_dir_q;
  logic [31:0] ip_src_q;
  logic [5:0]  ip_n_q;
  logic        isr_zero_q;     // ISR reads 0 after a push; the pushed word is isr_m
  logic        push_pend_q;    // a push was reserved last cycle: rx_wdata is its word now
  // Pin-write operands, applied one cycle later.
  logic [7:0]  pr_ss_we, pr_ss_val, pr_we, pr_mov, pr_set;
  logic        pr_ss_dir, pr_dir, pr_odir, pr_park;
  logic [1:0]  pr_kind;
  logic [31:0] pr_osr;
  logic [5:0]  pr_n;
  logic [2:0]  pr_obase, pr_sbase;

  // Effective OSR and ISR, from flops only (ready before the SRAM word).
  wire [31:0] osr_eff   = osr_dir_q ? (osr_q >> osr_cnt_q) : (osr_q << osr_cnt_q);
  wire [31:0] ip_mask   = (ip_n_q == 6'd32) ? 32'hFFFF_FFFF : ((32'd1 << ip_n_q) - 32'd1);
  wire [31:0] ip_bits   = ip_src_q & ip_mask;
  wire [5:0]  ip_inv    = 6'd32 - ip_n_q;
  wire [31:0] ip_merged = ip_dir_q ? ((isr_q >> ip_n_q) | (ip_bits << ip_inv))
                                   : ((isr_q << ip_n_q) | ip_bits);
  wire [31:0] isr_m     = ip_v_q ? ip_merged : isr_q;
  wire [31:0] isr_eff   = isr_zero_q ? 32'd0 : isr_m;
  wire        in_last_eff = ip_v_q ? (ip_dir_q ? ip_merged[31] : ip_merged[0]) : in_last_q;
  logic        stalled_q, idle_q;

  wire is_running = (state_q == pio_pkg::SM_RUNNING);

  // ===========================================================================
  // 1. Issue: the SRAM word read on the previous edge runs on an SM cycle
  //    while RUNNING, once its predecessor's delay has run out.
  // ===========================================================================
  // An SM cycle while running; RESTART wins and executes nothing.
  wire        sm_cycle = is_running & sm_en & ~restart_pulse;
  // An instruction is evaluated this cycle (delay cycles evaluate nothing).
  wire        issue    = sm_cycle & (delay_q == 9'd0);
  wire [31:0] word     = instr;

  // ===========================================================================
  // 2. Decode: names match docs/isa.md. No other section indexes `word`.
  // ===========================================================================
  wire [7:0]  opx      = word[31:24];                     // SET literal high bits
  wire [3:0]  jmp_pg   = word[23:20];                     // JMP page offset
  wire [3:0]  dlyhi    = word[19:16];                     // delay high bits
  wire [2:0]  op       = word[15:13];
  wire [4:0]  dss      = word[12:8];                      // shared delay / side-set field
  wire [2:0]  jmp_cond = word[7:5];
  wire [4:0]  jmp_addr = word[4:0];
  wire        wait_pol = word[7];
  wire [1:0]  wait_src = word[6:5];
  wire [4:0]  wait_idx = word[4:0];
  wire [2:0]  sd       = word[7:5];                       // IN source; OUT, MOV, SET destination
  wire [5:0]  bitcount = {word[4:0] == 5'd0, word[4:0]};  // IN/OUT: 0 means 32
  wire        is_pull  = word[7];
  wire        if_flag  = word[6];                         // iffull or ifempty
  wire        block    = word[5];
  wire [1:0]  mov_op   = word[4:3];
  wire [2:0]  mov_src  = word[2:0];
  wire [12:0] set_data = {opx, word[4:0]};
  wire [2:0]  ext_sub  = word[7:5];
  wire [1:0]  crc_bsrc = word[4:3];
  wire        crc_dir  = word[2];                         // 0 reflected, 1 normal
  wire        reserved = isa_pkg::is_reserved(word);

  // Page guard: PC in a page outside the profile's PAGES faults like a
  // reserved word. PC and PAGES are both flops, so this is ready long before
  // the SRAM data and adds only an OR to the fault term.
  // (PAGES goes through a plain wire: Icarus 12 rejects a variable index
  // into a struct member.)
  wire [15:0] pages    = cfg.exec.pages;
  wire [3:0]  pc_page  = pc_q[8:5];
  wire        page_bad = ~pages[pc_page];
  wire        bad      = reserved | page_bad;

  // ===========================================================================
  // 3. Side-set and delay split (sideset_count 0 to 5, includes the enable bit)
  // ===========================================================================
  wire [2:0] ss_count = cfg.pins.sideset_count;
  wire       ss_opt   = cfg.exec.side_en;          // dss[4] is a per-instruction enable
  wire [2:0] dly_bits = 3'd5 - ss_count;
  wire [8:0] delay    = ({5'd0, dlyhi} << dly_bits) | {4'd0, dss & (5'h1f >> ss_count)};
  wire       ss_valid = (ss_count != 3'd0) & (~ss_opt | dss[4]);
  wire [2:0] ss_width = ss_count - {2'd0, ss_opt}; // used only when ss_valid
  wire [4:0] ss_data  = (ss_opt ? {1'b0, dss[3:0]} : dss) >> dly_bits;

  // Side-set applies whenever an instruction is evaluated, stalled or not,
  // except on a faulting word.
  wire ss_apply = issue & ~bad & ss_valid;
  wire [7:0] ss_we_c  = ss_apply ? pio_pkg::range_mask8(cfg.pins.sideset_base, {1'b0, ss_width}) : 8'd0;
  wire [7:0] ss_val_c = pio_pkg::rotl8({3'd0, ss_data}, cfg.pins.sideset_base);
  wire       ss_dir_c = cfg.exec.side_pindir;

  // ===========================================================================
  // 4. Stall check
  // ===========================================================================
  // Thresholds and counts: a field of 0 means 32.
  // Read the fields into plain wires first: Icarus 12 evaluates
  // {cfg.shift.push_thresh == 0, cfg.shift.push_thresh} as 0.
  wire [4:0] push_f  = cfg.shift.push_thresh;
  wire [4:0] pull_f  = cfg.shift.pull_thresh;
  wire [5:0] push_th = {push_f == 5'd0, push_f};
  wire [5:0] pull_th = {pull_f == 5'd0, pull_f};

  // Input pins, program-relative: bit 0 is IN_BASE; bits 31:8 read 0.
  wire [7:0]  pins_rel = pio_pkg::rotr8(pins_in, cfg.pins.in_base);
  wire [31:0] in_pins  = {24'd0, pins_rel};

  // WAIT: the selected pin. GPIO and PIN indexes are 0 to 7 (8 to 31 are
  // reserved); JMPPIN wraps modulo 8.
  wire [2:0] jmp_pin   = cfg.exec.jmp_pin;
  wire [2:0] widx_gpio = wait_idx[2:0];
  wire [2:0] widx_jpin = jmp_pin + {1'b0, wait_idx[1:0]};
  wire       w_gpio    = pins_in[widx_gpio];
  wire       w_pin     = pins_rel[widx_gpio];
  wire       w_jmppin  = pins_in[widx_jpin];
  logic wait_bit;
  always_comb begin
    case (wait_src)
      isa_pkg::WAIT_GPIO:   wait_bit = w_gpio;
      isa_pkg::WAIT_PIN:    wait_bit = w_pin;
      isa_pkg::WAIT_JMPPIN: wait_bit = w_jmppin;
      default:              wait_bit = 1'b0;  // reserved (faults)
    endcase
  end

  // IN: shift count after this IN, saturating at 32.
  wire [6:0] isr_cnt_sum = {1'b0, isr_cnt_q} + {1'b0, bitcount};
  wire [5:0] isr_cnt_in  = (isr_cnt_sum > 7'd32) ? 6'd32 : isr_cnt_sum[5:0];
  // PROTOTYPE: same test without an adder after the SRAM word. With push_th
  // at most 32, (isr_cnt_q + bitcount, saturated at 32) >= push_th exactly when
  // bitcount >= push_th - isr_cnt_q (or isr_cnt_q already reaches push_th).
  // push_need comes from flops only.
  wire       push_met    = (isr_cnt_q >= push_th);
  wire [5:0] push_need   = push_th - isr_cnt_q;
  wire       autopush_go = cfg.shift.autopush & (push_met | (bitcount >= push_need));

  // OUT: autopull refills an exhausted OSR inside the OUT itself (no
  // background refill), stalling while TX is empty.
  wire       osr_exhausted = (osr_cnt_q >= pull_th);
  wire       autopull_go   = cfg.shift.autopull & osr_exhausted;

  // PUSH IFFULL / PULL IFEMPTY do nothing below threshold. With autopull on,
  // any PULL also does nothing until the OSR is exhausted.
  wire push_noop = if_flag & (isr_cnt_q < push_th);
  wire pull_noop = (if_flag | cfg.shift.autopull) & ~osr_exhausted;

  // EXT CRC from an OSR bit reads the bit the next OUT will shift. When
  // autopull would refill first, that bit comes from the TX head, and the
  // CRC stalls on an empty TX exactly as the OUT would.
  wire crc_from_osr = (ext_sub == isa_pkg::EXT_CRC) & ~crc_bsrc[1];

  logic stall_wait, stall_tx, stall_rx;
  always_comb begin
    stall_wait = 1'b0;
    stall_tx   = 1'b0;   // stalled on empty TX (PULL, autopull, CRC lookahead)
    stall_rx   = 1'b0;   // stalled on full RX (PUSH or autopush)
    case (op)
      isa_pkg::OP_WAIT:     stall_wait = (wait_bit != wait_pol);
      isa_pkg::OP_IN:       stall_rx   = autopush_go & rx_full;
      isa_pkg::OP_OUT:      stall_tx   = autopull_go & tx_empty;
      isa_pkg::OP_EXT:      stall_tx   = crc_from_osr & autopull_go & tx_empty;
      isa_pkg::OP_PUSHPULL: begin
        if (is_pull) stall_tx = block & ~pull_noop & tx_empty;
        else         stall_rx = block & ~push_noop & rx_full;
      end
      default: ;
    endcase
  end
  wire stall = ~bad & (stall_wait | stall_tx | stall_rx);

  // The instruction completes this cycle and its effects commit.
  wire commit = issue & ~bad & ~stall;
  wire fault  = issue & bad;

  // ===========================================================================
  // 5. Execute
  // ===========================================================================
  // IN source and shift.
  logic [31:0] in_src;
  always_comb begin
    case (sd)
      isa_pkg::IN_PINS: in_src = in_pins;
      isa_pkg::IN_X:    in_src = x_q;
      isa_pkg::IN_Y:    in_src = y_q;
      isa_pkg::IN_ISR:  in_src = isr_eff;
      isa_pkg::IN_OSR:  in_src = osr_eff;
      default:          in_src = 32'd0;  // NULL (100/101 reserved)
    endcase
  end
  // Masks and shifts by 1 to 32; a shift by 32 gives 0.
  wire [31:0] cnt_mask = (bitcount == 6'd32) ? 32'hFFFF_FFFF : ((32'd1 << bitcount) - 32'd1);
  wire [5:0]  cnt_inv  = 6'd32 - bitcount;
  wire [31:0] in_bits  = in_src & cnt_mask;
  wire [31:0] isr_in   = cfg.shift.in_shiftdir ? ((isr_q >> bitcount) | (in_bits << cnt_inv))
                                               : ((isr_q << bitcount) | in_bits);
  // The bit at the ISR's shift-in end after this IN, kept through autopush.
  wire        in_last  = cfg.shift.in_shiftdir ? isr_in[31] : isr_in[0];

  // OUT: shift from the OSR, or from the TX head when autopull refills.
  wire [31:0] osr_src   = autopull_go ? tx_head : osr_eff;
  wire [5:0]  osr_cnt0  = autopull_go ? 6'd0 : osr_cnt_q;
  wire [6:0]  osr_sum   = {1'b0, osr_cnt0} + {1'b0, bitcount};
  wire [5:0]  osr_cnt_o = (osr_sum > 7'd32) ? 6'd32 : osr_sum[5:0];
  wire [31:0] out_data  = cfg.shift.out_shiftdir ? (osr_src & cnt_mask) : (osr_src >> cnt_inv);
  wire [31:0] osr_out   = cfg.shift.out_shiftdir ? (osr_src >> bitcount) : (osr_src << bitcount);

  // MOV source, operation.
  wire [3:0]  status_lvl = cfg.exec.status_sel ? rx_level : tx_level;
  wire [31:0] status_val = (status_lvl < cfg.exec.status_n) ? 32'hFFFF_FFFF : 32'd0;
  logic [31:0] mov_val, mov_res;
  wire  [31:0] mov_rev;
  for (genvar i = 0; i < 32; i = i + 1) begin : g_rev
    assign mov_rev[i] = mov_val[31 - i];
  end
  always_comb begin
    case (mov_src)
      isa_pkg::MOV_SRC_PINS:   mov_val = in_pins;
      isa_pkg::MOV_SRC_X:      mov_val = x_q;
      isa_pkg::MOV_SRC_Y:      mov_val = y_q;
      isa_pkg::MOV_SRC_STATUS: mov_val = status_val;
      isa_pkg::MOV_SRC_ISR:    mov_val = isr_eff;
      isa_pkg::MOV_SRC_OSR:    mov_val = osr_eff;
      default:                 mov_val = 32'd0;  // NULL (100 reserved)
    endcase
  end
  always_comb begin
    case (mov_op)
      isa_pkg::MOV_OP_INVERT:  mov_res = ~mov_val;
      isa_pkg::MOV_OP_REVERSE: mov_res = mov_rev;
      default:                 mov_res = mov_val;
    endcase
  end

  // JMP condition.
  wire  jmp_pin_bit = pins_in[jmp_pin];
  logic jmp_true;
  always_comb begin
    case (jmp_cond)
      isa_pkg::JMP_ALWAYS:   jmp_true = 1'b1;
      isa_pkg::JMP_NOT_X:    jmp_true = (x_q == 32'd0);
      isa_pkg::JMP_X_DEC:    jmp_true = (x_q != 32'd0);
      isa_pkg::JMP_NOT_Y:    jmp_true = (y_q == 32'd0);
      isa_pkg::JMP_Y_DEC:    jmp_true = (y_q != 32'd0);
      isa_pkg::JMP_X_NE_Y:   jmp_true = (x_q != y_q);
      isa_pkg::JMP_PIN:      jmp_true = jmp_pin_bit;
      default:               jmp_true = ~osr_exhausted;  // !OSRE
    endcase
  end

  // EXT CRC bit and step. OSR sources look through a pending autopull.
  wire [3:0] crc_bits = {1'b0, in_last_eff, osr_src[31], osr_src[0]};  // by crc_bsrc (11 reserved)
  wire       crc_b    = crc_bits[crc_bsrc];
  wire       crc_fb   = (crc_dir ? crc_q[31] : crc_q[0]) ^ crc_b;
  wire [31:0] crc_step = (crc_dir ? (crc_q << 1) : (crc_q >> 1)) ^ (crc_fb ? poly_q : 32'd0);

  // Pin writes: OUT and MOV use the OUT range, SET the SET range.
  wire [8:0] jmp_target = {pc_q[8:5] + jmp_pg, jmp_addr};
  wire [8:0] out_pc     = {pc_q[8:5], out_data[4:0]};
  wire [8:0] mov_pc     = {pc_q[8:5], mov_res[4:0]};
  wire [7:0] out_mask   = pio_pkg::range_mask8(cfg.pins.out_base, cfg.pins.out_count);
  wire [7:0] set_mask   = pio_pkg::range_mask8(cfg.pins.set_base, cfg.pins.set_count);
  wire [7:0] out_pval   = pio_pkg::rotl8(out_data[7:0], cfg.pins.out_base);
  wire [7:0] mov_pval   = pio_pkg::rotl8(mov_res[7:0], cfg.pins.out_base);
  wire [7:0] set_pval   = pio_pkg::rotl8(set_data[7:0], cfg.pins.set_base);
  wire [31:0] set_word  = {19'd0, set_data};

  // Effects of a committed instruction. Defaults hold everything.
  logic [31:0] x_d, y_d, isr_d, osr_d, crc_d, poly_d;
  logic [5:0]  isr_cnt_d, osr_cnt_d;
  logic        in_last_d;
  logic        jump;           // PC <- jump_pc
  logic [8:0]  jump_pc;
  logic        pop, push, drop_rx, trig;
  logic [31:0] push_word;
  logic [7:0]  p_we, p_val;
  logic        p_dir;
  logic [1:0]  p_kind;         // 0 OUT, 1 MOV, 2 SET (which operand the pin value comes from)
  logic        osr_load;       // OSR gets a new unshifted value
  logic [2:0]  isr_op;         // 0 keep, 1 IN, 2 IN+autopush, 3 PUSH, 4 PUSH dropped, 5 load isr_d

  always_comb begin
    x_d       = x_q;
    y_d       = y_q;
    isr_d     = isr_q;
    osr_d     = osr_q;
    isr_cnt_d = isr_cnt_q;
    osr_cnt_d = osr_cnt_q;
    in_last_d = in_last_q;
    crc_d     = crc_q;
    poly_d    = poly_q;
    jump      = 1'b0;
    jump_pc   = jmp_target;
    pop       = 1'b0;
    push      = 1'b0;
    drop_rx   = 1'b0;   // non-blocking PUSH to a full RX: word lost
    push_word = isr_q;
    trig      = 1'b0;
    p_we      = 8'd0;
    p_val     = 8'd0;
    p_dir     = 1'b0;
    p_kind    = 2'd0;
    osr_load  = 1'b0;
    isr_op    = 3'd0;

    case (op)
      isa_pkg::OP_JMP: begin
        jump = jmp_true;
        if (jmp_cond == isa_pkg::JMP_X_DEC) x_d = x_q - 32'd1;
        if (jmp_cond == isa_pkg::JMP_Y_DEC) y_d = y_q - 32'd1;
      end

      isa_pkg::OP_WAIT: ;  // completes when the pin matches

      isa_pkg::OP_IN: begin
        in_last_d = in_last;
        isr_op    = autopush_go ? 3'd2 : 3'd1;
        if (autopush_go) begin
          push      = 1'b1;
          push_word = isr_in;
          isr_d     = 32'd0;
          isr_cnt_d = 6'd0;
        end else begin
          isr_d     = isr_in;
          isr_cnt_d = isr_cnt_in;
        end
      end

      isa_pkg::OP_OUT: begin
        pop       = autopull_go;
        osr_d     = autopull_go ? tx_head : osr_q;   // unshifted; the count does the shift
        osr_load  = autopull_go;
        osr_cnt_d = osr_cnt_o;
        case (sd)
          isa_pkg::OUT_PINS: begin
            p_we  = out_mask;
            p_val = out_pval;
          end
          isa_pkg::OUT_X:       x_d = out_data;
          isa_pkg::OUT_Y:       y_d = out_data;
          isa_pkg::OUT_PINDIRS: begin
            p_we  = out_mask;
            p_val = out_pval;
            p_dir = 1'b1;
          end
          isa_pkg::OUT_PC: begin
            jump    = 1'b1;
            jump_pc = out_pc;
          end
          isa_pkg::OUT_ISR: begin
            isr_op    = 3'd5;
            isr_d     = out_data;
            isr_cnt_d = bitcount;
          end
          default: ;  // NULL (111 reserved)
        endcase
      end

      isa_pkg::OP_PUSHPULL: begin
        if (is_pull) begin
          if (!pull_noop) begin
            osr_cnt_d = 6'd0;
            osr_load  = 1'b1;
            if (tx_empty) osr_d = x_q;           // non-blocking: OSR <- X
            else begin
              osr_d = tx_head;
              pop   = 1'b1;
            end
          end
        end else begin
          if (!push_noop) begin
            isr_d     = 32'd0;
            isr_cnt_d = 6'd0;
            isr_op    = rx_full ? 3'd4 : 3'd3;
            if (rx_full) drop_rx = 1'b1;         // non-blocking: word lost
            else         push    = 1'b1;
          end
        end
      end

      isa_pkg::OP_MOV: begin
        case (sd)
          isa_pkg::MOV_DST_PINS: begin
            p_we  = out_mask;
            p_kind = 2'd1;
            p_val = mov_pval;
          end
          isa_pkg::MOV_DST_X:       x_d = mov_res;
          isa_pkg::MOV_DST_Y:       y_d = mov_res;
          isa_pkg::MOV_DST_PINDIRS: begin
            p_we  = out_mask;
            p_kind = 2'd1;
            p_val = mov_pval;
            p_dir = 1'b1;
          end
          isa_pkg::MOV_DST_PC: begin
            jump    = 1'b1;
            jump_pc = mov_pc;
          end
          isa_pkg::MOV_DST_ISR: begin
            isr_op    = 3'd5;
            isr_d     = mov_res;
            isr_cnt_d = 6'd0;
          end
          isa_pkg::MOV_DST_OSR: begin
            osr_load  = 1'b1;
            osr_d     = mov_res;
            osr_cnt_d = 6'd0;
          end
          default: ;  // 100 reserved
        endcase
      end

      isa_pkg::OP_EXT: begin
        case (ext_sub)
          isa_pkg::EXT_CRC:   crc_d = crc_step;
          isa_pkg::EXT_CRCLD: begin
            crc_d  = x_q;
            poly_d = y_q;
          end
          isa_pkg::EXT_CRCRD: x_d = crc_q;
          default:            trig = 1'b1;  // EXT_FITRIG (100 to 111 reserved)
        endcase
      end

      default: begin  // OP_SET
        case (sd)
          isa_pkg::SET_PINS: begin
            p_we  = set_mask;
            p_kind = 2'd2;
            p_val = set_pval;
          end
          isa_pkg::SET_X: x_d = set_word;
          isa_pkg::SET_Y: y_d = set_word;
          default: begin  // SET_PINDIRS
            p_we  = set_mask;
            p_kind = 2'd2;
            p_val = set_pval;
            p_dir = 1'b1;
          end
        endcase
      end
    endcase
  end

  // Pin writes, stage 2: from operands registered at the end of the
  // instruction's cycle, so every pin update lands one cycle later.
  wire [5:0]  pr_inv  = 6'd32 - pr_n;
  wire [31:0] pr_mask = (pr_n == 6'd32) ? 32'hFFFF_FFFF : ((32'd1 << pr_n) - 32'd1);
  wire [31:0] pr_shr  = pr_osr >> pr_inv;
  wire [31:0] pr_msk  = pr_osr & pr_mask;
  wire [7:0]  pr_out  = pr_odir ? pr_msk[7:0] : pr_shr[7:0];
  wire [7:0]  pr_vo   = pio_pkg::rotl8(pr_out, pr_obase);
  wire [7:0]  pr_vm   = pio_pkg::rotl8(pr_mov, pr_obase);
  wire [7:0]  pr_vs   = pio_pkg::rotl8(pr_set, pr_sbase);
  assign ss_we    = pr_ss_we;
  assign ss_val   = pr_ss_val;
  assign ss_dir   = pr_ss_dir;
  assign pw_we    = pr_we;
  assign pw_val   = (pr_kind == 2'd0) ? pr_vo : ((pr_kind == 2'd1) ? pr_vm : pr_vs);
  assign pw_dir   = pr_dir;
  assign tx_pop   = commit & pop;
  assign rx_push  = commit & push;
  assign rx_wdata = isr_m;    // the word of the push reserved last cycle
  assign fi_trig_pulse = commit & trig;

  // FDEBUG events.
  assign evt_txstall = issue & ~bad & stall_tx;
  assign evt_rxstall = issue & ~bad & (stall_rx | (commit & drop_rx));

  // ===========================================================================
  // 6. Next PC and fetch address
  // ===========================================================================
  wire [8:0] pc_seq   = (pc_q == cfg.exec.wrap_top) ? cfg.exec.wrap_bottom : pc_q + 9'd1;
  wire [8:0] entry_pc = cfg.entry_pc;
  logic [8:0] pc_d;
  always_comb begin
    if (restart_pulse)      pc_d = entry_pc;
    else if (commit & jump) pc_d = jump_pc;
    else if (commit)        pc_d = pc_seq;
    else                    pc_d = pc_q;
  end
  assign fetch_addr = pc_d;

  // ===========================================================================
  // 7. State registers
  // ===========================================================================
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state_q       <= pio_pkg::SM_STOPPED;
      fault_cause_q <= pio_pkg::FAULT_NONE;
      pc_q          <= 9'd0;
      x_q           <= 32'd0;
      y_q           <= 32'd0;
      isr_q         <= 32'd0;
      osr_q         <= 32'd0;
      isr_cnt_q     <= 6'd0;
      osr_cnt_q     <= 6'd32;
      delay_q       <= 9'd0;
      crc_q         <= 32'd0;
      poly_q        <= 32'd0;
      in_last_q     <= 1'b0;
      osr_dir_q     <= 1'b0;
      ip_v_q        <= 1'b0;
      ip_dir_q      <= 1'b0;
      ip_src_q      <= 32'd0;
      ip_n_q        <= 6'd0;
      isr_zero_q    <= 1'b0;
      push_pend_q   <= 1'b0;
      pr_ss_we      <= 8'd0;
      pr_ss_val     <= 8'd0;
      pr_ss_dir     <= 1'b0;
      pr_we         <= 8'd0;
      pr_dir        <= 1'b0;
      pr_kind       <= 2'd0;
      pr_osr        <= 32'd0;
      pr_n          <= 6'd0;
      pr_mov        <= 8'd0;
      pr_set        <= 8'd0;
      pr_obase      <= 3'd0;
      pr_sbase      <= 3'd0;
      pr_odir       <= 1'b0;
      pr_park       <= 1'b0;
      stalled_q     <= 1'b0;
      idle_q        <= 1'b0;
    end else begin
      // State: a fault wins; FAULTED leaves only through CLEAR; RESTART does
      // not change the state. The cause is kept while FAULTED.
      if (fault) begin
        state_q       <= pio_pkg::SM_FAULTED;
        fault_cause_q <= page_bad ? pio_pkg::FAULT_PAGE : pio_pkg::FAULT_RESERVED;
      end else if (state_q == pio_pkg::SM_FAULTED) begin
        if (clear_fault_pulse) begin
          state_q       <= pio_pkg::SM_STOPPED;
          fault_cause_q <= pio_pkg::FAULT_NONE;
        end
      end else begin
        state_q <= enable ? pio_pkg::SM_RUNNING : pio_pkg::SM_STOPPED;
      end

      pc_q <= pc_d;

      // PROTOTYPE per-cycle registers: pin-write operands and push pending.
      push_pend_q <= rx_push;
      // ISR: a committed IN is pending for exactly one cycle, then folded in.
      // The operand flops load every cycle (no commit enable); they are read
      // only while ip_v_q is set.
      ip_src_q    <= in_src;
      ip_n_q      <= bitcount;
      ip_dir_q    <= cfg.shift.in_shiftdir;
      pr_ss_we    <= ss_we_c;
      pr_ss_val   <= ss_val_c;
      pr_ss_dir   <= ss_dir_c;
      pr_we       <= commit ? p_we : 8'd0;
      pr_dir      <= p_dir;
      pr_kind     <= p_kind;
      pr_osr      <= osr_src;
      pr_n        <= bitcount;
      pr_mov      <= mov_res[7:0];
      pr_set      <= set_data[7:0];
      pr_obase    <= cfg.pins.out_base;
      pr_sbase    <= cfg.pins.set_base;
      pr_odir     <= cfg.shift.out_shiftdir;
      pr_park     <= restart_pulse;

      if (restart_pulse) begin
        x_q       <= 32'd0;
        y_q       <= 32'd0;
        isr_q     <= 32'd0;
        osr_q     <= 32'd0;
        isr_cnt_q <= 6'd0;
        osr_cnt_q <= 6'd32;    // OSR starts exhausted
        delay_q   <= 9'd0;
        crc_q     <= 32'd0;
        poly_q    <= 32'd0;
        in_last_q <= 1'b0;
        ip_v_q    <= 1'b0;
        isr_zero_q <= 1'b0;
        stalled_q <= 1'b0;
        idle_q    <= 1'b0;
      end else begin
        if (commit) begin
          x_q       <= x_d;
          y_q       <= y_d;
          osr_q     <= osr_d;
          isr_cnt_q <= isr_cnt_d;
          osr_cnt_q <= osr_cnt_d;
          crc_q     <= crc_d;
          poly_q    <= poly_d;
          if (osr_load) osr_dir_q <= cfg.shift.out_shiftdir;
          // ISR state is updated every cycle below (PROTOTYPE).
        end

        // ISR (PROTOTYPE): fold the pending IN every cycle.
        ip_v_q     <= commit & (isr_op == 3'd1 || isr_op == 3'd2);
        isr_zero_q <= commit & (isr_op == 3'd2 || isr_op == 3'd3);
        in_last_q  <= in_last_eff;
        if (commit && isr_op == 3'd5)      isr_q <= isr_d;
        else if (commit && isr_op == 3'd4) isr_q <= 32'd0;
        else                               isr_q <= isr_eff;

        // Delay: loaded when an instruction completes, counted per SM cycle.
        if (commit)
          delay_q <= delay;
        else if (sm_cycle & (delay_q != 9'd0))
          delay_q <= delay_q - 9'd1;

        // Status, from SM cycles that evaluate an instruction. IDLE: stalled
        // at the program's idle point (profile IDLE_PC).
        if (issue) begin
          stalled_q <= stall;
          idle_q    <= stall & (pc_q == cfg.idle_pc);
        end
      end
    end
  end

  assign pc           = pc_q;
  assign state        = state_q;
  assign fault_cause  = fault_cause_q;
  assign running      = is_running;
  assign stalled      = stalled_q;
  assign idle         = idle_q;
  assign restart_park = pr_park;

endmodule
