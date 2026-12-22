---
module: pio_sm
file: src/pio_sm.sv
parent: pio_unit
instance: u_core
children: [pio_decode]
connects_to: [pio_clkdiv, pio_fifo_pair, pio_pin_latch, pio_imem (via pio_unit), register_map (via pio_unit)]
build_step: 5.3 to 5.7
tags: [core, pc, x, y, isr, osr, crc, ext, shift, autopush, autopull, exec, stall, fault, wrap, side-set, delay]
---
# pio_sm

Single-stage PIO core. On each `sm_en` cycle: delay, select (pending EXEC else IMEM), side-set, stall check, execute, next PC, delay load. One instruction per SM cycle, 1 + delay cycles each. Faults on reserved words with PC left on the bad word. Sends pin writes as already-rotated 8-bit masks; never applies PIN_EN, park or pad logic.

## Ports

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `sm_en` | in | 1 | pio_clkdiv.sm_en | SM cycle enable |
| `enable` | in | 1 | pio_unit.enable | Run while high; without RESTART resumes at current PC |
| `restart_pulse` | in | 1 | pio_unit.restart_pulse | PC <- cfg.entry_pc; clear X, Y, ISR, OSR, CRC, POLY, counts, delay, pending EXEC |
| `clear_fault_pulse` | in | 1 | pio_unit.clear_fault_pulse | FAULTED -> STOPPED |
| `exec_pulse` | in | 1 | pio_unit.exec_pulse | Host INSTR while stopped: runs once next system cycle |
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
| `evt_txstall` | out | 1 (pulse) | pio_unit.evt_txstall | PULL stalled on empty TX |
| `evt_rxstall` | out | 1 (pulse) | pio_unit.evt_rxstall | PUSH stalled on full RX |
| `fi_trig_pulse` | out | 1 (pulse) | pio_unit.fi_trig_pulse | EXT FITRIG committed this SM cycle |

## Behavior reminders

- Stall: WAIT false; blocking PULL on empty TX; blocking PUSH on full RX; OUT with autopull and nothing to pull; IN with autopush and RX full. A stalled instruction changes nothing but the stall flag (and side-set); its delay does not start.
- Next PC: jump target {PC[8:5] + PG, addr} if taken; else WRAP_BOTTOM if PC == WRAP_TOP; else PC + 1 mod 512. OUT/MOV PC: {PC[8:5], value[4:0]}. Words from OUT/MOV EXEC are source[15:0] with XT = 0.
- Fetch: `fetch_addr` = next PC when the SM advances this cycle, else `pc` (sm_en low, delay counting, stall, STOPPED). In the `restart_pulse` cycle it is `cfg.entry_pc`. It is driven in every state, so while STOPPED the SRAM keeps re-reading `pc` and the right word is ready on resume. This path (SRAM Q, decode, stall/condition, next-PC mux, SRAM address setup) is the critical path; keep it free of extra logic.
- `instr` is ignored unless the SM is RUNNING: while stopped it can briefly hold a word the host is reading, which must not execute or fault.
- Delay counter is 9 bits: {DLYHI, low delay bits}. SET literal is {OPX, data}, 13 bits.
- OUT EXEC / MOV EXEC ignore their own delay; the executed word runs next SM cycle with its own delay.
- Pin ranges: OUT/MOV PINS use OUT_BASE/OUT_COUNT; SET uses SET_BASE/SET_COUNT; side-set uses SIDESET_BASE; IN/WAIT PIN/MOV from PINS use IN_BASE; JMP PIN uses JMP_PIN (absolute); WAIT GPIO is absolute. All wrap modulo 8.
- A reserved word applies no side-set.
- EXT (see `docs/isa.md`): CRC and POLY are 32-bit registers inside pio_sm, cleared on RESTART. CRC feeds one bit per instruction; CRCLD loads CRC <- X and POLY <- Y; CRCRD loads X <- CRC; FITRIG raises `fi_trig_pulse`. No EXT sub-op stalls.
- WAIT JMPPIN reads pin (JMP_PIN + idx[1:0]) mod 8.
