# SoC Handover Notes (`realesrgan_aes_soc`)

> Language: **English** | [Tiếng Việt](SOC_HANDOVER.md)

- **Target**: AMD Kria KV260 (`xck26-sfvc784-2LV-c`, board `xilinx.com:kv260_som:part0:1.4`), Vivado **2025.2**
- **Top Block Design / Wrapper**: `realesrgan_aes_soc` / `realesrgan_aes_soc_wrapper`
- **PL Accelerators**:
  1. `R_ESRGAN_ACCELERATOR` (`doan.local:soc:axi_R_ESRGAN_ACCELERATOR:1.0`, rev 4 — Real-ESRGAN x2plus INT8 ABI v4 @ **200 MHz**)
  2. `aes_final_ip_0` (`doan.local:soc:aes_final_ip:1.0`, rev 1 — 6-core AES-256-GCM @ **100 MHz**)

## 1. Block Design Instances, Clocks & Address Map

6 IP instances in `realesrgan_aes_soc`:
- `zynq_ultra_ps_e_0`: ARM Cortex-A53 + DDR4 controller, sources `pl_clk0` (100 MHz), `pl_clk1` (200 MHz), `pl_resetn0`, receives `pl_ps_irq0[0]` (GIC SPI #89, Linux IRQ ID 121).
- `axi_smc`: Dual-clock SmartConnect (`aclk` 100 MHz, `aclk1` 200 MHz), `NUM_SI=2`, `NUM_MI=3` (handles bus width conversion and CDC).
- `R_ESRGAN_ACCELERATOR`: 200 MHz (`LOCAL_WORKSPACE_BYTES=1310720`, `PIXELS_PER_CYCLE=4`, `READ_BURST_BEATS=64`).
- `aes_final_ip_0`: 100 MHz (no IRQ, no DMA; software polls `STATUS[0]`).
- `rst` / `rst_200M`: `proc_sys_reset` blocks generating active-low `peripheral_resetn` (100 MHz) and `peripheral_resetn_200M` (200 MHz).

| Master | Slave / Target | Base Address | Range | Notes |
|---|---|---:|---:|---|
| `zynq_ultra_ps_e_0/M_AXI_HPM0_FPD` | `R_ESRGAN_ACCELERATOR/S_AXI` | `0xA000_0000` | `4 KB` | CSR `0x00..0x3C` |
| `zynq_ultra_ps_e_0/M_AXI_HPM0_FPD` | `aes_final_ip_0/s00_axi` | `0xA001_0000` | `64 KB` | Internal decode `0x00..0xFC` |
| `R_ESRGAN_ACCELERATOR/M_AXI` | `HPC0_DDR_LOW` | `0x0000_0000` | `2 GB` | All DMA buffers must sit in `DDR_LOW < 0x8000_0000` |

## 2. `R_ESRGAN_ACCELERATOR` Register Map (`0xA000_0000`)

C header: [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h). Detailed RTL & binary stream spec: [`ip/realesrgan_x2plus/ABI.en.md`](../ip/realesrgan_x2plus/ABI.en.md).

| Offset | Register | Access | Description |
|---:|---|---:|---|
| `0x00` | `ID` | RO | Returns `0x31583252` (`R2X1`); writes return `SLVERR` |
| `0x04` | `CONTROL` | WO | Write `bit[0]=1` to `START` when idle (`BUSY=1` returns `SLVERR`) |
| `0x08` | `STATUS` | RO | `bit[0]` BUSY, `bit[1]` DONE (sticky), `bit[2]` ERROR (sticky) |
| `0x0C` | `IRQ_STATUS` | RW1C | `bit[0]` mirrors `irq` (high on DONE/ERROR); write `1` to clear |
| `0x10` | `ERROR_CODE` | RO | `0` OK, `1` config/overlap/`DDR_LOW`, `2` ABI v4 header, `3` model EOF/bounds/shift/`concat_shift`, `4` AXI error |
| `0x14` | `LAYER_INDEX` | RO | Completed Conv layers (`0..351`) |
| `0x18..0x1C` | `MODEL_BASE`, `MODEL_BYTES` | RW* | 8B-aligned physical address & size (`>= 544`, 23 RRDB = `16,821,328 B`) |
| `0x20..0x24` | `WORKSPACE_BASE`, `WORKSPACE_BYTES` | RW* | 8B-aligned workspace, min `2624 * ceil(W/2) * ceil(H/2)` B |
| `0x28..0x2C` | `INPUT_BASE`, `OUTPUT_BASE` | RW* | 8B-aligned non-overlapping RGB888 buffers in `DDR_LOW` |
| `0x30..0x3C` | `WIDTH`, `HEIGHT`, `INPUT_STRIDE`, `OUTPUT_STRIDE` | RW* | ROI `2..256`, min strides `3*W` and `6*W` |

*\*Writing `0x18..0x3C` while `BUSY=1` returns AXI `SLVERR`.*

Software sequence ([`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py)): check `ID` & `BUSY==0` -> allocate 4 non-overlapping 8B-aligned buffers in `DDR_LOW` -> load `x2plus_v4.bin` & input RGB -> flush D-cache -> clear `IRQ_STATUS` (`1`) -> write `0x18..0x3C` -> write `CONTROL=1` -> wait IRQ / poll `IRQ_STATUS[0]` -> check `STATUS==0x2`, clear `IRQ_STATUS`, invalidate output D-cache.

## 3. `aes_final_ip_0` Register Map (`0xA001_0000`)

C header: [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h). Fixed block format per call: **256-bit Key**, **96-bit Nonce**, **512-bit (64 B) Data (`PT1..4` / `CT1..4`)**, **160-bit (20 B) AAD**, **128-bit Tag** (~45 cycles/block cold, ~24 cycles warm same key at 100 MHz). Multi-word fields use **MSB-first** word ordering (e.g., `0x00 = Key[255:224]`).

| Offset | Group | Access | Words | Notes |
|---:|---|---:|---:|---|
| `0x00..0x1C` | `KEY[0..7]` | RW | 8 | 256-bit key (`0x00` MSB .. `0x1C` LSB) |
| `0x20..0x28` | `NONCE[0..2]` | RW | 3 | 96-bit IV |
| `0x2C..0x68` | `PT1..PT4` | RW | 16 | Four 128-bit input blocks (`PT` on encrypt, `CT` on decrypt) |
| `0x6C..0x7C` | `AAD[0..4]` | RW | 5 | 160-bit authenticated header |
| `0x80` | `CONTROL` | RW | 1 | `bit[0]` `start` (rising `0->1` edge), `bit[1]` `mode` (`0`=Enc, `1`=Dec), `bit[2]` `soft_rst` |
| `0x84..0xC0` | `CT1..CT4` | RO | 16 | Four 128-bit output blocks |
| `0xC4..0xD0` | `TAG[0..3]` | RO | 4 | Hardware-computed 128-bit GMAC tag |
| `0xD4` | `STATUS` | RO | 1 | `bit[0]` `done`, `bit[1]` `tag_match`, `bit[2]` `soft_rst` |
| `0xD8..0xE4` | `TAG_RX[0..3]` | RW | 4 | Expected tag for `mode=1` comparison |
| `0xE8..0xF8` | `SCRATCH[0..4]` | RW | 5 | Scratch registers |
| `0xFC` | `ID_CYCLES` | RO/RW | 1 | Reset value `0` reads `{16'hAE52, last_cycles[15:0]}` |

Call flow: load `KEY`, `NONCE`, `PT1..4`, `AAD` (+ `TAG_RX` if decrypting) -> ensure `CONTROL[0]=0` -> write `(mode << 1) | 1` to `CONTROL` -> poll `STATUS[0]==1` -> read `CT1..4`, `TAG`, `STATUS[1]` -> write `(mode << 1)` to clear `start`.

## 4. Implementation Summary (`impl_2`, Vivado 2025.2)

- **Timing (`342,065` endpoints)**: `clk_pl_1` (200 MHz) `WNS = +0.262 ns`, `WHS = +0.014 ns`; `clk_pl_0` (100 MHz) `WNS = +2.348 ns`, `WHS = +0.012 ns` (0 failing endpoints).
- **Resources**: LUT `51,455` (`43.93%`), FF `56,808` (`24.25%`), BRAM `40` (`27.78%`), URAM `48` (`75.00%`), DSP48E2 `1,088` (`87.18%`).
- **Power & DRC**: Vectorless estimate `3.490 W` ($T_j = 33.1\,^\circ\text{C}$), 0 DRC/methodology errors (1 `TIMING-9` CDC warning across 100/200 MHz SmartConnect).
- **Verification**: XSim RTL simulation (`ip/realesrgan_x2plus/tb/run_xsim_hw.py`) and physical KV260 runs ([`benchmarks/kv260_sd_card_results/`](../benchmarks/kv260_sd_card_results/README.md)) both pass bit-exact checks.

## 5. Handover File Index

- **FPGA / Vivado**: [`Vivado/project/project.xpr`](../Vivado/project/project.xpr), [`realesrgan_aes_soc.bd`](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd), [`Vivado/ip_repo_realesrgan_aes/`](../Vivado/ip_repo_realesrgan_aes/), [`ip/realesrgan_x2plus/rtl/`](../ip/realesrgan_x2plus/rtl/), [`ip/realesrgan_x2plus/tb/run_xsim_hw.py`](../ip/realesrgan_x2plus/tb/run_xsim_hw.py), [`constraints/kv260.xdc`](../constraints/kv260.xdc), [`Vivado/project/project.runs/impl_2/`](../Vivado/project/project.runs/impl_2/).
- **Embedded / Linux / Vitis**: [`Vivado/hw_export/realesrgan_aes_soc_wrapper.xsa`](../Vivado/hw_export/realesrgan_aes_soc_wrapper.xsa), [`realesrgan_aes_soc.hwh`](../Vivado/hw_export/realesrgan_aes_soc.hwh), [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h), [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h).
- **AI / PYNQ / KV260 Demo**: [`Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit`](../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit), [`ip/realesrgan_x2plus/pack_x2plus_hw.py`](../ip/realesrgan_x2plus/pack_x2plus_hw.py), [`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py), [`ip/realesrgan_x2plus/reference/`](../ip/realesrgan_x2plus/reference/), [`benchmarks/kv260_sd_card_results/`](../benchmarks/kv260_sd_card_results/README.md).
