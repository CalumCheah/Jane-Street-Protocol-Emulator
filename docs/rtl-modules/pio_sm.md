---
module: pio_sm
file: src/pio_sm.sv
parent: pio_unit
instance: u_core
children: []
connects_to: [pio_clkdiv, pio_fifo_pair, pio_pin_latch, pio_imem (via pio_unit), register_map (via pio_unit)]
build_step: 5.3 to 5.7
tags: [core, decode, reserved, legality, pc, x, y, isr, osr, crc, ext, shift, autopush, autopull, exec, stall, fault, wrap, side-set, delay]
---
# pio_sm

Single-stage PIO core. On each `sm_en` cycle: delay, select (pending EXEC else IMEM), side-set, stall check, execute, next PC, delay load. One instruction per SM cycle, 1 + delay cycles each. Faults on reserved words with PC left on the bad word. Sends pin writes as already-rotated 8-bit masks; never applies PIN_EN, park or pad logic. Decodes the instruction itself.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `sm_en` | in | 1 | pio_clkdiv.sm_en | SM cycle enable |
| `enable` | in | 1 | pio_unit.enable | Run while high; without RESTART resumes at current PC |
| `restart_pulse` | in | 1 | pio_unit.restart_pulse | PC <- cfg.entry_pc; clear X, Y, ISR, OSR, CRC, POLY, delay, pending EXEC; ISR count 0, OSR count 32 (exhausted) |
| `clear_fault_pulse` | in | 1 | pio_unit.clear_fault_pulse | FAULTED -> STOPPED |
| `exec_pulse` | in | 1 | pio_unit.exec_pulse | Host INSTR while STOPPED: runs once next system cycle (ignored otherwise) |
| `exec_instr` | in | 32 | pio_unit.exec_instr | Host INSTR word |
| `cfg` | in | profile_t | pio_unit.cfg | entry_pc, exec, shift, pins |
| `pc` | out | 9 | pio_unit.pc | Program counter of the word now executing |
| `fetch_addr` | out | 9 | pio_unit.imem_addr | Next PC, registered by the SRAM on this edge (= `pc` when not advancing) |
| `instr` | in | 32 | pio_unit.imem_data | Word for this cycle (read on the previous edge) |
| `pins_in` | in | 8 | pio_unit.pins_in | Synchronized, absolute pin numbering |
| `tx_empty` | in | 1 | pio_fifo_pair.tx_empty | TX empty |
| `tx_head` | in | 32 | pio_fifo_pair.tx_head | TX head word |
| `tx_pop` | out | 1 | pio_fifo_pair.sm_pop | PULL or autopull consumed a word |
| `rx_full` | in | 1 | pio_fifo_pair.rx_full | RX full |
| `rx_push` | out | 1 | pio_fifo_pair.sm_push | PUSH or autopush |
| `rx_wdata` | out | 32 | pio_fifo_pair.sm_wdata | ISR value pushed |
| `tx_level` | in | 4 | pio_fifo_pair.tx_level | For MOV STATUS |
| `rx_level` | in | 4 | pio_fifo_pair.rx_level | For MOV STATUS |
| `ss_we` | out | 8 | pio_pin_latch.ss_we | Side-set pin mask (rotated); asserted even on a stalled cycle |
| `ss_val` | out | 8 | pio_pin_latch.ss_val | Side-set values (rotated) |
| `ss_dir` | out | 1 | pio_pin_latch.ss_dir | 1 = side-set writes DIR (SIDE_PINDIR) |
| `pw_we` | out | 8 | pio_pin_latch.pw_we | OUT/SET/MOV pin mask (rotated) |
| `pw_val` | out | 8 | pio_pin_latch.pw_val | Values (rotated) |
| `pw_dir` | out | 1 | pio_pin_latch.pw_dir | 0 PINS, 1 PINDIRS |
| `restart_park` | out | 1 (pulse) | pio_pin_latch.restart_park | Load park levels (on RESTART) |
| `state` | out | 2 | pio_unit.state | sm_state_e |
| `running` | out | 1 | pio_unit.running, pio_clkdiv.run | state_q == RUNNING |
| `stalled` | out | 1 | pio_unit.stalled | Last SM cycle stalled |
| `idle` | out | 1 | pio_unit.idle | Stalled on blocking PULL/autopull with TX empty |
| `evt_txstall` | out | 1 (pulse) | pio_unit.evt_txstall | Blocking PULL, or OUT with autopull, stalled on empty TX (RP2350 FDEBUG.TXSTALL) |
| `evt_rxstall` | out | 1 (pulse) | pio_unit.evt_rxstall | Blocking PUSH, or IN with autopush, stalled on full RX; or a non-blocking PUSH dropped a word (RP2350 FDEBUG.RXSTALL) |
| `fi_trig_pulse` | out | 1 (pulse) | pio_unit.fi_trig_pulse | EXT FITRIG committed this SM cycle |

## Code structure

Decode is written inline here; there is no decode module and no decoded struct. Keep the file in this order, one commented section each, so it reads as the life of one instruction:

1. **Select:** `word` = pending EXEC word, else `instr` from the SRAM (host INSTR while stopped).
2. **Decode:** plain named slices of `word`, all in one block. No other section indexes `word`.
3. **Side-set and delay split.**
4. **Stall check.**
5. **Execute:** one `case (op)` with a branch per opcode.
6. **Next PC and fetch address.**
7. **State registers:** one `always_ff`.

```systemverilog
// 2. Decode: names match docs/isa.md
wire [7:0] opx        = word[31:24];              // SET literal high bits
wire [3:0] jmp_pg     = word[23:20];              // JMP page offset
wire [3:0] dlyhi      = word[19:16];              // delay high bits
wire [2:0] op         = word[15:13];
wire [4:0] dss        = word[12:8];               // shared delay / side-set field
wire [2:0] jmp_cond   = word[7:5];
wire [4:0] jmp_addr   = word[4:0];
wire       wait_pol   = word[7];
wire [1:0] wait_src   = word[6:5];
wire [4:0] wait_idx   = word[4:0];
wire [2:0] sd         = word[7:5];                // IN source; OUT, MOV, SET destination
wire [5:0] bitcount   = {word[4:0] == 5'd0, word[4:0]};  // IN/OUT: 0 means 32
wire       is_pull    = word[7];
wire       if_flag    = word[6];                  // iffull or ifempty
wire       block      = word[5];
wire [1:0] mov_op     = word[4:3];
wire [2:0] mov_src    = word[2:0];
wire [12:0] set_data  = {opx, word[4:0]};
wire [2:0] ext_sub    = word[7:5];
wire [1:0] crc_bsrc   = word[4:3];
wire       crc_dir    = word[2];                  // 0 reflected, 1 normal
wire       reserved   = isa_pkg::is_reserved(word);

// 3. Side-set and delay split (sideset_count 0 to 5, includes the enable bit)
wire [2:0] ss_count   = cfg.pins.sideset_count;
wire       ss_opt     = cfg.exec.side_en;         // dss[4] is a per-instruction enable
wire [2:0] dly_bits   = 3'd5 - ss_count;
wire [8:0] delay      = ({5'd0, dlyhi} << dly_bits) | {4'd0, dss & (5'h1f >> ss_count)};
wire       ss_valid   = (ss_count != 3'd0) & (~ss_opt | dss[4]);
wire [2:0] ss_width   = ss_count - {2'd0, ss_opt};    // used only when ss_valid
wire [4:0] ss_data    = (ss_opt ? {1'b0, dss[3:0]} : dss) >> dly_bits;
```

- Overlapping names are intended: `word[7:5]` is a condition, a destination or a sub-op depending on `op`, and each opcode branch uses only its own names.
- Compare against the `isa_pkg` enums (`OP_JMP`, `wait_src_e`, ...), never raw numbers.
- Legality stays in the generated `isa_pkg::is_reserved`, so RTL and model share one definition. Test it on all 65,536 core words plus XT cases through a small wrapper in `test/unit/`; then check in `pio_sm` that a reserved word faults.

## Behavior reminders

- Stall: WAIT false; blocking PULL on empty TX; blocking PUSH on full RX; OUT with autopull, OSR exhausted (count >= PULL_THRESH) and TX empty; IN with autopush whose count after the shift reaches PUSH_THRESH while RX is full. A stalled instruction changes nothing but the stall flag (and side-set); its delay does not start.
- Autopull refills only inside an OUT: an OUT that finds the OSR exhausted pops TX and shifts the new word in the same cycle (count restarts from 0). There is no refill after the shift and none on other cycles. This differs from RP2350 (datasheet 11.5.4.2), which also refills in the background and stalls an OUT one cycle to refill: the pin timing of an autopull program differs from the RP2350 only when TX was empty as an OUT came up (here the OUT runs on the first cycle data is present, one SM cycle earlier), and the TX level drops later, which MOV STATUS can see.
- PUSH IFFULL and PULL IFEMPTY do nothing below the threshold, with or without autopush/autopull. With autopull on, every PULL also does nothing while the OSR is not exhausted (count < PULL_THRESH), as on RP2350.
- Non-blocking PULL on empty TX: OSR <- X, count 0. Non-blocking PUSH on full RX: the word is lost, ISR and its count clear, `evt_rxstall` pulses.
- Counts: IN and OUT add the bit count, saturating at 32. A successful PUSH or autopush clears the ISR count; PULL and autopull clear the OSR count; MOV ISR and MOV OSR clear their count; OUT ISR, n sets the ISR count to n.
- IN PINS and MOV from PINS read the 8 pins rotated so bit 0 is IN_BASE; bits 31:8 read 0.
- JMP X-- and Y-- decrement whether or not the jump is taken.
- Next PC: jump target {PC[8:5] + PG, addr} if taken; else WRAP_BOTTOM if PC == WRAP_TOP; else PC + 1 mod 512. OUT/MOV PC: {PC[8:5], value[4:0]}. Words from OUT/MOV EXEC are source[15:0] with XT = 0.
- Fetch: `fetch_addr` = next PC when the SM advances this cycle, else `pc` (sm_en low, delay counting, stall, STOPPED). In the `restart_pulse` cycle it is `cfg.entry_pc`. It is driven in every state, so while STOPPED the SRAM keeps re-reading `pc` and the right word is ready on resume. This path (SRAM Q, decode, stall/condition, next-PC mux, SRAM address setup) is the critical path; keep it free of extra logic.
- `instr` is ignored unless the SM is RUNNING: while stopped it can briefly hold a word the host is reading, which must not execute or fault.
- Delay counter is 9 bits: {DLYHI, low delay bits}, packed with no gap. SET literal is {OPX, data}, 13 bits.
- OUT EXEC / MOV EXEC ignore their own delay and advance PC as usual; the executed word runs next SM cycle with its own delay and side-set, and does not advance PC (only a jump or PC write moves it). If it stalls it stays latched and retries.
- Host INSTR (`exec_pulse`) is accepted only while STOPPED. It is latched in the same EXEC latch (overwriting a pending OUT/MOV EXEC word) and runs on the next system cycle, ignoring the divider and its own delay, with its side-set. It does not advance PC. If it would stall it has no effect; a reserved host word faults (STOPPED -> FAULTED). A latched host word never runs once the SM is RUNNING.
- State: ENABLE is sampled on each edge (STOPPED <-> RUNNING); an instruction in the cycle where ENABLE falls still runs. A reserved word moves to FAULTED from either state; only `clear_fault_pulse` leaves FAULTED (to STOPPED). RESTART does not change the state. A faulting EXEC word stays latched, like PC on a bad word.
- `stalled` and `idle` update on running SM cycles that evaluate an instruction (not delay cycles); RESTART clears them.
- Pin ranges: OUT/MOV PINS use OUT_BASE/OUT_COUNT; SET uses SET_BASE/SET_COUNT; side-set uses SIDESET_BASE; IN/WAIT PIN/MOV from PINS use IN_BASE; JMP PIN uses JMP_PIN (absolute); WAIT GPIO is absolute. All wrap modulo 8.
- A reserved word applies no side-set.
- EXT (see `docs/isa.md`): CRC and POLY are 32-bit registers inside pio_sm, cleared on RESTART. CRC feeds one bit per instruction; CRCLD loads CRC <- X and POLY <- Y; CRCRD loads X <- CRC; FITRIG raises `fi_trig_pulse`. No EXT sub-op stalls.
- WAIT JMPPIN reads pin (JMP_PIN + idx[1:0]) mod 8.
