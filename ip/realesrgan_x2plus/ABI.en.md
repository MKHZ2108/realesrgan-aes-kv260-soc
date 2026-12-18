# Real-ESRGAN x2plus INT8 Hardware ABI (v4)

> Language: **English** | [Tiếng Việt](ABI.md)

ARM loads a sequential, ROI-independent parameter blob into DDR, writes the DMA address and dimension registers, and pulses `START` once. Hardware sequences the full `RealESRGAN_x2plus` graph (`pixel_unshuffle` -> `conv_first` -> `1..23` RRDB -> `conv_body` + `trunk_add` -> `up1` -> `conv_up1` -> `up2` -> `conv_up2` -> `conv_hr` -> `conv_last`), strips reflect padding, maps RGB888 x2 back to DDR in 64-bit bursts, and asserts `irq` after the final AXI `BVALID`.

## RTL Hierarchy (11 files, 3 levels)

Vivado Block Design top [`axi_R_ESRGAN_ACCELERATOR.v`](rtl/axi_R_ESRGAN_ACCELERATOR.v) (`LOCAL_WORKSPACE_BYTES=1310720` — `0` or 8-byte multiple in `0..16777216`, 40 URAM288 recommended vs KV260 max 56 URAM = `1,835,008` B; `PIXELS_PER_CYCLE=4`; `READ_BURST_BEATS=64` in `1..256`) wraps [`esrgan_top.sv`](rtl/esrgan_top.sv) across 4 blocks listed in [`rtl/rtl_sources.f`](rtl/rtl_sources.f):

1. [`esrgan_csr.sv`](rtl/esrgan_csr.sv): AXI4-Lite slave (`0x00..0x3C`), split `AW`/`W` channel decode, glitch-free `irq` (holds interrupt on W1C collision), returns `SLVERR` on writes while `BUSY`.
2. [`esrgan_dma_mem.sv`](rtl/esrgan_dma_mem.sv): 64-bit AXI4 master (`SUPPORTS_NARROW_BURST=0`), `S_DEC` register stage, 40 internal URAM288 blocks (`LOCAL_WORKSPACE_BYTES`, 2-cycle `OREG` read), 64x64-bit prefetch buffer with 4 KiB boundary guard and RGB/Model tag routing.
3. [`esrgan_ctrl.sv`](rtl/esrgan_ctrl.sv) + [`esrgan_simd_unit.sv`](rtl/esrgan_simd_unit.sv): Hardwired `RealESRGAN_x2plus` graph sequencer, `DDR_LOW` (`<= 0x8000_0000`) and overlap checks over the multi-cycle `ST_CFG` pipeline, distributed-RAM Ingress/Egress RGB LUTs (`194 RAMD64E`, 1 B/cycle load), 7-stage SIMD `Add` and `Nearest x2`.
4. [`esrgan_conv_engine.sv`](rtl/esrgan_conv_engine.sv): 3x3 conv engine on `32x6` tiles with 4 buffer stages (`b0..b3`) feeding 4 MAC quads:
   - [`esrgan_conv_banks.sv`](rtl/esrgan_conv_banks.sv): 2-cycle registered reads (`URAM OREG`, `BRAM DOA_REG`) for 4 activation URAM banks (`8` URAM288), 16 weight BRAM banks (`32` RAMB36), and 16 output tile BRAM banks (`16` RAMB18).
   - [`esrgan_mac_array.sv`](rtl/esrgan_mac_array.sv) + 4x [`esrgan_mac_quad.sv`](rtl/esrgan_mac_quad.sv): 4 quadrants of `4 pixel x 4 Cout x 16 Cin` (`4 x 256 = 1,024` DSP48E2 with `AREG/BREG/MREG/PREG`), per-quad `q_act_vec` latches, 2-stage psum readout (`quad_psum` -> `psum_sel`).
   - [`esrgan_requant_unit.sv`](rtl/esrgan_requant_unit.sv): 13-stage requant pipeline (`32x32` + `8x32` LeakyReLU single-DSP48E2 decomposition, separate shift and clamp stages).

## Sequential Parameter Format (ABI v4, 8-byte aligned)

All fields are little-endian and 8-byte aligned for linear DMA streaming:

- Header (`0x000..0x01F`, 32 B):
  - `0x000`: `[31:0] magic = 0x31583252` (`R2X1`), `[63:32] version = 4`
  - `0x008`: `[31:0] total_model_bytes` (8-byte aligned, `544..model_bytes`; startup prefetch stops at `model_base + 32` before opening to `model_base + total_model_bytes` with no AXI AR issued past this bound), `[63:32] num_rrdb` (`1..23`, default `23`)
  - `0x010..0x01F`: reserved `0`
- RGB LUTs (`0x020..0x21F`, 512 B): `rgb_input_lut[0..255]` (`int8` in `[0, 127]`) at `0x020..0x11F`; `rgb_output_lut[0..255]` (`uint8` indexed by `val_i8 + 128`) at `0x120..0x21F`.
- Layer stream from `0x220` (in network order):
  - Conv: `32 B` header (`conv_shift` `0..31`, `leaky_shift` `0` for linear or `1..31`, `concat_shift` `0` when `Cin <= 64` or `1..31` when `Cin > 64`, `leaky_pos`, `leaky_neg`, `concat_mul[0..4]`; range or `Cin` rule mismatch raises `ERROR_CODE = 3`), followed by `Cout_padded16` `{bias_i32, coeff_i32}` pairs (`8 B/ch`), and packed weights ordered `(og, ig, tap 0..8, lane 0..15, ic_in_group 0..15)` (`16 B/lane`).
  - Residual Add: `16 B` `{mul_a_i32, mul_b_i32, add_shift_u64}` (`add_shift_u64` in `0..31`; `> 31` raises `ERROR_CODE = 3`).

All 92 identity `mul_constant(0.2)` ops are folded out. Full 23-RRDB blob size is `16,821,328 B`, bit-exact against `vector_01.npz` (`0/102,144 B` diff).

## Fixed Workspace Layout (from `WORKSPACE_BASE`)

Let `pad_w = width + (width % 2)`, `pad_h = height + (height % 2)`, `lr_w = pad_w / 2`, `lr_h = pad_h / 2`, `plane_lr = lr_w * lr_h`, `U = 32 * plane_lr`:
- Minimum workspace: `82 * U = 2624 * plane_lr` B (e.g. `128x64` ROI requires `5,373,952 B`; `112x76` ROI requires `5,583,872 B`).
- Hardware computes slot offsets via shift/add with no descriptor table: `OFF_FIRST (0)`, `OFF_RRDB (2U)`, `OFF_RDB (4U)`, `OFF_X1..X4 (6U..9U)`, `OFF_TMP (10U)`, `OFF_TAIL_A/B (2U, 10U)`, `OFF_HR_0/1 (18U, 50U)`, `OFF_HR_OUT (32U)`.

## AXI4-Lite CSR Map (`0x00..0x3C`)

| Offset | Register | Description |
|---:|---|---|
| `0x00` | `ID` | Read-only `0x31583252` |
| `0x04` | `CONTROL` | Write bit 0 = `1` to `START` when idle (writes while `BUSY` return `SLVERR`) |
| `0x08` | `STATUS` | Bit 0 `BUSY`, bit 1 `DONE`, bit 2 `ERROR` |
| `0x0C` | `IRQ_STATUS` | Bit 0 active-high `irq`, write `1` to clear (W1C) |
| `0x10` | `ERROR_CODE` | `1`: config/overlap/`DDR_LOW`; `2`: invalid v4 header; `3`: model underrun/overrun, shift > 31, or `Cin`/`concat_shift` mismatch; `4`: AXI error |
| `0x14` | `LAYER_INDEX` | Completed Conv layer count (`0..351`) |
| `0x18..0x24` | `MODEL_BASE`, `MODEL_BYTES`, `WORKSPACE_BASE`, `WORKSPACE_BYTES` | 8-byte aligned addresses and sizes in `DDR_LOW` (`< 0x8000_0000`) |
| `0x28..0x2C` | `INPUT_BASE`, `OUTPUT_BASE` | Non-overlapping RGB888 I/O addresses in `DDR_LOW` |
| `0x30..0x3C` | `WIDTH`, `HEIGHT`, `INPUT_STRIDE`, `OUTPUT_STRIDE` | ROI `2..256`; min strides `3*W` and `6*W` |

## Verification & Vivado 2025.2 Post-Route Results

Run Vivado XSim (`xvlog` + `xelab` + `xsim`) using the bundled `fix_5x3_r1` fixture (no PyTorch required):

```powershell
# All 3 URAM configs (4096 B, 0 B, 1310720 B)
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
# Positive + negative tests with LOCAL_WORKSPACE_BYTES=4096
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --local-bytes 4096 --burst-beats 16
```

Repack `x2plus_v4.bin`, verify against `vector_01.npz`, or generate custom fixtures (requires `torch`, `numpy`, `pillow`):

```powershell
python ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
python ip/realesrgan_x2plus/pack_x2plus_hw.py fixture --output ip/realesrgan_x2plus/out/fix_custom --width 5 --height 3 --num-rrdb 1
```

Post-route SoC metrics on Kria KV260 (`xck26-sfvc784-2LV-c`, Vivado 2025.2, rev 4) for `R_ESRGAN_ACCELERATOR`:
- Resources: `32,174` CLB LUTs (`31,941` Logic, `194` LUTRAM, `39` SRL), `38,116` CLB FFs (`0` latches), `40` BRAM (`32` RAMB36E2 + `16` RAMB18E2), `48` URAM288 (`75.00%`), `1,088` DSP48E2 (`87.18%`).
- Timing (`clk_pl_1 = 200.000 MHz`, `292,811` endpoints): `WNS +0.262 ns`, `TNS 0.000 ns`, `WHS +0.014 ns`, `THS 0.000 ns`, `0` violations.
- Reports: [`../../Vivado/reports/build_rev4_timing.rpt`](../../Vivado/reports/build_rev4_timing.rpt) and [`../../Vivado/reports/build_rev4_utilization_hier.rpt`](../../Vivado/reports/build_rev4_utilization_hier.rpt).
