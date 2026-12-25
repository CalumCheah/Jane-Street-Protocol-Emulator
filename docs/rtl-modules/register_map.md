---
module: register_map
file: src/register_map.sv
parent: tt_um_pio_engine
instance: u_regs
connects_to: [host_spi, profile_regs, pio_imem, pio_unit, fault_injector, gpio_fabric, tt_um_pio_engine]
build_step: 7
tags: [host, registers, decode, refusal, host_err, irq, ctrl, fdebug, host16, imem load, fault]
---
# register_map

Decodes host requests and applies refusal rules. Owns CTRL, the active profile number, HOST_ERR, IRQ_EN, PIN_EN, PINCFG, PARK, IMEM_ADDR, FDEBUG, the injector settings and HOST16 packing. Responds 1 cycle after accepting, or 2 for the first half of an accepted IMEM_DATA read. A write refusal is recorded during processing. A read refusal is recorded on `rd_commit`, when the host finishes clocking the refused transfer. Clears CTRL.ENABLE in the cycle it sees `sm_state` == FAULTED.

The RTL implements atomic TXF writes. A pending TX upper half can still carry across CS frames. Same-frame enforcement, RXF pair handling and IMEM_DATA frame-end cleanup are planned.

## Ports

### Host handshake

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `req_valid` | in | 1 | host_spi.req_valid | Request available |
| `req_ready` | out | 1 | host_spi.req_ready | Accept |
| `req_write` | in | 1 | host_spi.req_write | 1 write |
| `req_bank` | in | 3 | host_spi.req_bank | Bank |
| `req_addr` | in | 8 | host_spi.req_addr | Register |
| `req_rsvd` | in | 1 | host_spi.req_rsvd | Header reserved bits set: refuse, cause 2 |
| `req_wdata` | in | 16 | host_spi.req_wdata | Write data |
| `rsp_valid` | out | 1 | host_spi.rsp_valid | Response |
| `rsp_rdata` | out | 16 | host_spi.rsp_rdata | Read data |
| `rsp_error` | out | 1 | host_spi.rsp_error | Refused |
| `rd_commit` | in | 1 (pulse) | host_spi.rd_commit | Finalize the last read, or record its refusal |
| `partial_error` | in | 1 (pulse) | host_spi.partial_error | CS_n rose in the middle of a 16-bit transfer, HOST_ERR cause 1 |
| `frame_end` (planned) | in | 1 (pulse) | host_spi.frame_end | End of CS frame. Process the final completed transfer before discarding unfinished pairing and read look-ahead |

### Profiles

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `prof_we` | out | 1 | profile_regs.we | Field write |
| `prof_wsel` | out | 2 | profile_regs.wsel | Profile = bank |
| `prof_waddr` | out | 4 | profile_regs.waddr | Register address [3:0] |
| `prof_wdata` | out | 16 | profile_regs.wdata | Data |
| `prof_rsel` | out | 2 | profile_regs.rsel | Readback profile |
| `prof_raddr` | out | 4 | profile_regs.raddr | Readback address |
| `prof_rdata` | in | 16 | profile_regs.rdata | Readback data |
| `prof_pages` | in | 64 | profile_regs.pages_of | PAGES of each profile, 16 bits each |
| `prof_entry_pcs` | in | 36 | profile_regs.entry_pc_of | ENTRY_PC of each profile, 9 bits each (ENABLE check) |
| `active_prof` | out | 2 | profile_regs.active_sel | Loads from CTRL.PROFILE on RESTART; must already hold the new value in the cycle `sm_restart_pulse` is high, because the SM fetches ENTRY_PC in that cycle |
| `act_cfg` | in | profile_t | profile_regs.act_cfg | Active profile (exec.host16, shift dirs) |

### Instruction memory

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `imem_host_own` | out | 1 | pio_imem.host_own | SM not RUNNING and CTRL.ENABLE clear: host accesses allowed. The host takes the port only in `imem_we` or `imem_re` cycles |
| `imem_we` | out | 1 (pulse) | pio_imem.host_we | IMEM_DATA write (second half-word). Never in a cycle where RESTART or ENABLE takes effect |
| `imem_re` | out | 1 (pulse) | pio_imem.host_re | IMEM_DATA read. Same restriction as `imem_we` |
| `imem_addr` | out | 9 | pio_imem.host_addr | IMEM_ADDR (auto-increments after each word) |
| `imem_wdata` | out | 32 | pio_imem.host_wdata | Word: [31:16] from the first write, [15:0] from the second |
| `imem_rdata` | in | 32 | pio_imem.host_rdata | Read word, valid only in the cycle after `imem_re`; capture it then |
| `imem_load_abort` | out | 1 (pulse) | pio_imem.load_abort | IMEM_ADDR written or an accepted IMEM_DATA read half committed |
| `imem_loaded` | in | 16 | pio_imem.loaded | LOADED per page |

### State machine

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `sm_enable` | out | 1 | pio_unit.enable | CTRL.ENABLE; cleared when `sm_state` is FAULTED |
| `sm_restart_pulse` | out | 1 | pio_unit.restart_pulse | CTRL.RESTART |
| `sm_clear_fault_pulse` | out | 1 | pio_unit.clear_fault_pulse | CLEAR[0] |
| `sm_state` | in | 2 | pio_unit.state | sm_state_e |
| `sm_fault_cause` | in | 2 | pio_unit.fault_cause | fault_cause_e, STATUS[7:6] |
| `sm_stalled` | in | 1 | pio_unit.stalled | STATUS[2] |
| `sm_idle` | in | 1 | pio_unit.idle | STATUS[3] |
| `sm_pc` | in | 9 | pio_unit.pc | DEBUG_PC |
| `evt_txstall` | in | 1 (pulse) | pio_unit.evt_txstall | Set FDEBUG.TXSTALL |
| `evt_rxstall` | in | 1 (pulse) | pio_unit.evt_rxstall | Set FDEBUG.RXSTALL |

### FIFOs

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `txf_push` | out | 1 | pio_unit.txf_push | TX write (after HOST16 packing) |
| `txf_wdata` | out | 32 | pio_unit.txf_wdata | TX word |
| `txf_full` | in | 1 | pio_unit.txf_full | Push refused, cause 4, sets TXOVER |
| `tx_level` | in | 4 | pio_unit.tx_level | STATUS[11:8] |
| `rxf_pop` | out | 1 | pio_unit.rxf_pop | On the final commit of a successful RXF word, one transfer with HOST16 or the lower half otherwise |
| `rxf_rdata` | in | 32 | pio_unit.rxf_rdata | RX head |
| `rxf_empty` | in | 1 | pio_unit.rxf_empty | Read refused, cause 4, sets RXUNDER |
| `rx_level` | in | 4 | pio_unit.rx_level | STATUS[15:12] |
| `fifo_clear_tx` | out | 1 (pulse) | pio_unit.fifo_clear_tx | CLEAR[2], refused while running |
| `fifo_clear_rx` | out | 1 (pulse) | pio_unit.fifo_clear_rx | CLEAR[3], refused while running |

### Pins and injector

| Port | Dir | Width | Peer | Description |
| --- | --- | --- | --- | --- |
| `pin_en` | out | 8 | pio_unit.pin_en, gpio_fabric.pin_en | PIN_EN |
| `od_mask` | out | 8 | gpio_fabric.od_mask | PINCFG[7:0] |
| `sync_bypass` | out | 8 | gpio_fabric.sync_bypass | PINCFG[15:8] |
| `park_en` | out | 8 | pio_unit.park_en, gpio_fabric.park_en | PARK[7:0] |
| `park_val` | out | 8 | pio_unit.park_val, gpio_fabric.park_val | PARK[15:8] |
| `fi_cfg` | out | fi_cfg_t | fault_injector.cfg, gpio_fabric (target, mode) | FI_CFG, FI_COUNT, FI_DELAY, FI_WIDTH |
| `fi_arm_pulse` | out | 1 | fault_injector.arm_pulse | FI_CTRL[0], after checks |
| `fi_cancel_pulse` | out | 1 | fault_injector.cancel_pulse | FI_CTRL[1] |
| `fi_state` | in | 2 | fault_injector.state | FI_CTRL read |
| `fi_busy` | in | 1 | fault_injector.busy | Blocks injector, PIN_EN and PINCFG writes |
| `irq` | out | 1 | top.uo_out[1] | High while any enabled condition holds |

## Register map (decode reference)

Header bank [14:12], address [7:0]. Banks 5 and 6 refused (cause 2). An address not listed is refused with cause 2; check all 8 address bits (the profile write port is 4 bits wide, so 0x12 must not alias to 0x02). Bits a register does not define must be written as 0: a write with any of them set is refused with cause 5.

### Profile banks 0 to 3 (writable any time, except the active profile while running: cause 3)

| Addr | Name | Bits |
| --- | --- | --- |
| 02 | ENTRY_PC | [8:0] |
| 03 | CLKDIV_INT | [15:0] |
| 04 | CLKDIV_FRAC | [7:0] |
| 05 | WRAP_BOTTOM | [8:0] |
| 0A | WRAP_TOP | [8:0] |
| 0B | PAGES | [15:0] pages the program uses |
| 0C | IDLE_PC | [8:0] the program's idle point: STATUS.IDLE = stalled with PC == IDLE_PC |
| 06 | SHIFTCTRL | [0] AUTOPUSH, [1] AUTOPULL, [2] IN_SHIFTDIR, [3] OUT_SHIFTDIR, [8:4] PUSH_THRESH, [13:9] PULL_THRESH, [14] FJOIN_TX, [15] FJOIN_RX |
| 07 | PINCTRL | [2:0] OUT_BASE, [6:3] OUT_COUNT, [9:7] SET_BASE, [13:10] SET_COUNT (0 to 8; 9 to 15 refused, cause 5) |
| 08 | PINCTRL2 (proposed) | [2:0] SIDESET_BASE, [5:3] SIDESET_COUNT (0 to 5; 6 and 7 refused, cause 5), [8:6] IN_BASE |
| 09 | EXECCTRL2 (proposed) | [0] SIDE_EN, [1] SIDE_PINDIR, [2] STATUS_SEL, [6:3] STATUS_N, [7] HOST16 (`exec.host16`), [10:8] JMP_PIN |

### SM bank 4

| Addr | Name | Access | Bits |
| --- | --- | --- | --- |
| 00 | STATUS | R | [1:0] state, [2] stalled, [3] IDLE (stalled at IDLE_PC), [5:4] active profile, [7:6] fault cause (0 none, 1 reserved word, 2 page outside PAGES), [11:8] TX level, [15:12] RX level |
| 01 | CLEAR | W | [0] clear fault, [1] clear FDEBUG, [2] empty TX and reset TX pairing, [3] empty RX (RX pairing reset planned) |
| 02 | FDEBUG | R | [0] TXSTALL, [1] RXSTALL, [2] TXOVER, [3] RXUNDER (sticky) |
| 0A | TXF | W, burst | HOST16 uses one transfer, placed in [31:16] if OUT_SHIFTDIR left or [15:0] if right. Otherwise uses two transfers, upper half first, with the full check and push on the lower half |
| 0B | RXF | R, burst | HOST16 reads [31:16] if IN_SHIFTDIR right or [15:0] if left. Otherwise uses two transfers, upper half first, and pops on a successful lower-half commit. The planned same-frame behavior checks empty on the upper-half request |
| 0C | DEBUG_PC | R | [8:0] PC ([8:5] is the page) |

### Global bank 7

| Addr | Name | Access | Bits |
| --- | --- | --- | --- |
| 00 | ID | R | 0x5045 |
| 01 | INFO | R | [3:0] SM count (1), [7:4] log2(IMEM words) - 5 (4 = 512 words), [15:8] version (0x04 = ISA v4, see docs/isa.md) |
| 02 | CTRL | RW | [0] ENABLE (cleared by hardware when the SM faults), [1] RESTART (self-clearing, flushes both FIFOs and resets TX pairing, with RX pairing reset planned), [5:4] PROFILE |
| 04 | PIN_EN | RW, stopped only | [7:0] |
| 05 | PINCFG | RW, stopped only | [7:0] open-drain, [15:8] SYNC_BYPASS |
| 06 | IRQ_EN | RW | [0] RX not empty, [4] TX not full, [8] fault, [9] HOST_ERR, [10] IDLE (proposed) |
| 07 | HOST_ERR | RW | [0] error (write 1 to clear), [7:4] first cause |
| 08 | IMEM_ADDR | RW | [8:0]; [8:5] is the page |
| 09 | IMEM_DATA | RW, burst | Two transfers per word, [31:16] first. The lower half completes a write or advances a read. Each accepted read half commits `imem_load_abort`. Refused while RUNNING or CTRL.ENABLE is set. Same-frame pairing is planned |
| 0A | PAGE_STATUS | R | [15:0] LOADED per page |
| 0B | PARK | RW, stopped only | [7:0] PARK_EN, [15:8] PARK_VAL |
| 10 | FI_CFG | RW | [2:0] target, [5:3] trigger, [6] edge rising, [8:7] mode, [9] trigger source (0 pin edges, 1 EXT FITRIG) |
| 11 | FI_COUNT | RW | [15:0] |
| 12 | FI_DELAY | RW | [15:0] |
| 13 | FI_WIDTH | RW | [15:0] |
| 14 | FI_CTRL | RW | Write [0] arm, [1] cancel. Read [1:0]: 0 idle, 1 armed, 2 waiting or active, 3 done |

## HOST_ERR causes

1 partial transfer (also an incomplete 32-bit pair at frame end once same-frame enforcement is implemented); 2 bad address, bank 5/6, header reserved bits set, read of a write-only register, or write to a read-only register; 3 refused by state; 4 FIFO full on write or empty on read; 5 value out of range (SIDESET_COUNT > 5, OUT_COUNT or SET_COUNT > 8) or undefined data bits set.

`HOST_ERR` retains the first cause until cleared. `FDEBUG.TXOVER` and `FDEBUG.RXUNDER` report FIFO errors. A burst can commit complete words before and after a refused word. The flags report errors without a word index.

## 32-bit data transfers

- **Framing (planned).** IMEM_DATA and FIFO accesses with HOST16 clear use two 16-bit transfers under one CS assertion, upper half first. A frame can carry multiple pairs. If CS rises after a completed upper half and before the lower half completes, discard the pending pair and record cause 1 if HOST_ERR is clear. Earlier completed pairs stay committed. The next frame starts at the upper half. Reject invalid headers, addresses, and access directions before starting a pair. An unclocked look-ahead alone creates no pending pair or error.
- **TXF.** Stage the upper half regardless of FIFO fullness. When the lower half is processed, check `txf_full` using the FIFO count at the start of that cycle. Push the complete word if space is available. Otherwise discard it, set `FDEBUG.TXOVER`, and record `HOST_ERR` cause 4 if no earlier error is latched. Either outcome makes the next transfer start a fresh pair. Accepted `CLEAR[2]` and `RESTART` discard a pending upper half. HOST16 checks fullness on its single transfer.
- **RXF (planned).** The upper-half request samples the FIFO head or the empty result. Its commit establishes the result for the pair. If empty, return zero for both halves and record `RXUNDER` and cause 4 once, at the upper-half commit. A newly arrived word remains queued for the next pair. A successful pair pops exactly once on the lower-half commit. Ending the frame after a successful upper half leaves that FIFO word queued for a fresh read.
- **IMEM_DATA.** Only the completed lower half writes the SRAM or advances IMEM_ADDR. An accepted upper-half read still aborts an in-progress page load when it commits. Writing IMEM_ADDR resets read and write pairing and aborts any page load in progress. With the planned frame handling, ending a frame with an unfinished pair leaves IMEM_ADDR at the word to retry. Frame-end cleanup on its own just clears pairing, so a load can continue across frames at a complete-word boundary.

## Refusal rules (all cause 3 unless noted)

- Write to the active profile while RUNNING.
- CTRL with ENABLE when, for the profile that will be active (CTRL.PROFILE if RESTART is set, else the active one): PAGES is 0, ENTRY_PC's page is not in PAGES, or any page in PAGES is not LOADED.
- PIN_EN, PINCFG or PARK write while RUNNING; PIN_EN or PINCFG write while `fi_busy`.
- IMEM_DATA read or write while RUNNING, or while CTRL.ENABLE is set (the SM owns the SRAM from the CTRL write that enables it).
- CLEAR[2] or CLEAR[3] while RUNNING.
- FI_CFG/COUNT/DELAY/WIDTH write while `fi_busy`.
- FI_CTRL arm when COUNT or WIDTH is 0, the injector is busy (armed, waiting or active), SM FAULTED, or target pin not in PIN_EN. Arm and cancel together: cancel wins, and the arm checks do not apply.
- TXF full at the completed write or RXF empty at a read request gives cause 4. See [32-bit data transfers](#32-bit-data-transfers) for when the error is recorded and how a burst continues.
- Profile write with a value out of range or undefined bits set: cause 5 (checked before the state rule; either refusal leaves the profile unchanged).

## Faults

When `sm_state` becomes FAULTED, CTRL.ENABLE is cleared. CLEAR[0] then moves the SM to STOPPED and it stays there; the host restarts it with a CTRL write, which re-runs the ENABLE checks above. This also covers IMEM: the SM can only become RUNNING through a CTRL write, never in a cycle where `imem_we` or `imem_re` is raised.
