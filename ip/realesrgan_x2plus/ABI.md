# ABI Real-ESRGAN x2plus INT8 (Hardware v4)

> Ngôn ngữ: [English](ABI.en.md) | **Tiếng Việt**

ARM nạp gói tham số tuần tự (không phụ thuộc kích thước ROI) vào DDR, cấu hình các thanh ghi địa chỉ/kích thước DMA và ghi `START` một lần. Phần cứng tự tuần tự hóa mạng `RealESRGAN_x2plus` (`pixel_unshuffle` -> `conv_first` -> `1..23` khối RRDB -> `conv_body` + `trunk_add` -> `up1` -> `conv_up1` -> `up2` -> `conv_up2` -> `conv_hr` -> `conv_last`), cắt viền reflect-pad, ánh xạ RGB888 x2 ghi về DDR theo burst 64-bit và phát `irq` sau phản hồi AXI `BVALID` cuối cùng.

## Kiến trúc RTL (11 file, 3 tầng)

Top tích hợp Vivado Block Design [`axi_R_ESRGAN_ACCELERATOR.v`](rtl/axi_R_ESRGAN_ACCELERATOR.v) (`LOCAL_WORKSPACE_BYTES=1310720` — `0` hoặc bội của `8` trong `0..16777216`, khuyến nghị 40 URAM288 trên KV260 tối đa 56 URAM = `1,835,008` B; `PIXELS_PER_CYCLE=4`; `READ_BURST_BEATS=64` trong `1..256`) bọc [`esrgan_top.sv`](rtl/esrgan_top.sv) gồm 4 khối liệt kê tại [`rtl/rtl_sources.f`](rtl/rtl_sources.f):

1. [`esrgan_csr.sv`](rtl/esrgan_csr.sv): AXI4-Lite slave (`0x00..0x3C`), giải mã tách kênh `AW`/`W`, thanh ghi ngắt `irq` chống glitch (ưu tiên giữ khi trùng W1C), trả `SLVERR` nếu ghi khi `BUSY`.
2. [`esrgan_dma_mem.sv`](rtl/esrgan_dma_mem.sv): AXI4 Master 64-bit (`SUPPORTS_NARROW_BURST=0`), tầng chốt giải mã `S_DEC`, 40 khối URAM288 nội bộ (`LOCAL_WORKSPACE_BYTES`, đọc 2 nhịp `OREG`), bộ đệm đọc trước 64x64-bit chống vượt biên 4 KiB và tách tag RGB/Model.
3. [`esrgan_ctrl.sv`](rtl/esrgan_ctrl.sv) + [`esrgan_simd_unit.sv`](rtl/esrgan_simd_unit.sv): Bộ đếm phần cứng quét đúng cấu trúc mạng `RealESRGAN_x2plus`, kiểm tra biên `DDR_LOW` (`<= 0x8000_0000`) và chồng lấn qua pipeline `ST_CFG`, bảng tra Ingress/Egress RGB LUT trên Distributed RAM (`194 RAMD64E`, nạp 1 B/nhịp), SIMD `Add` 7 tầng và `Nearest x2`.
4. [`esrgan_conv_engine.sv`](rtl/esrgan_conv_engine.sv): Engine tích chập 3x3 theo tile `32x6` kèm 4 tầng đệm `b0..b3` từ RAM tới 4 khu MAC:
   - [`esrgan_conv_banks.sv`](rtl/esrgan_conv_banks.sv): Đọc đồng bộ 2 nhịp (`URAM OREG`, `BRAM DOA_REG`) cho 4 bank Activation URAM (`8` URAM288), 16 bank Weight BRAM (`32` RAMB36), 16 bank Output tile BRAM (`16` RAMB18).
   - [`esrgan_mac_array.sv`](rtl/esrgan_mac_array.sv) + 4x [`esrgan_mac_quad.sv`](rtl/esrgan_mac_quad.sv): 4 khu `4 pixel x 4 Cout x 16 Cin` (`4 x 256 = 1,024` DSP48E2 với `AREG/BREG/MREG/PREG`), trạm chốt `q_act_vec` riêng từng khu, đọc tổng psum 2 tầng (`quad_psum` -> `psum_sel`).
   - [`esrgan_requant_unit.sv`](rtl/esrgan_requant_unit.sv): Pipeline chuẩn hóa 13 tầng (`32x32` + `8x32` LeakyReLU phân rã đơn DSP48E2, tách riêng nhịp dịch bit và bão hòa clamp).

## Định dạng gói tham số tuần tự (ABI v4, căn lề 8 byte)

Toàn bộ dữ liệu dùng little-endian và căn lề 8 byte để DMA đọc tuần tự:

- Header (`0x000..0x01F`, 32 B):
  - `0x000`: `[31:0] magic = 0x31583252` (`R2X1`), `[63:32] version = 4`
  - `0x008`: `[31:0] total_model_bytes` (căn lề 8 byte, `544..model_bytes`; prefetch khởi động dừng ở `model_base + 32` trước khi mở tới `model_base + total_model_bytes`, không phát AXI AR vượt biên này), `[63:32] num_rrdb` (`1..23`, mặc định `23`)
  - `0x010..0x01F`: dự phòng `0`
- Bảng tra RGB (`0x020..0x21F`, 512 B): `rgb_input_lut[0..255]` (`int8` trong `[0, 127]`) tại `0x020..0x11F`; `rgb_output_lut[0..255]` (`uint8` theo chỉ số `val_i8 + 128`) tại `0x120..0x21F`.
- Luồng lớp từ `0x220` (đúng thứ tự mạng):
  - Conv: header `32 B` (`conv_shift` `0..31`, `leaky_shift` `0` nếu tuyến tính hoặc `1..31`, `concat_shift` bắt buộc `0` khi `Cin <= 64` và `1..31` khi `Cin > 64`, `leaky_pos`, `leaky_neg`, `concat_mul[0..4]`; sai miền hoặc sai quy tắc `Cin` trả `ERROR_CODE = 3`), tiếp theo là `Cout_padded16` cặp `{bias_i32, coeff_i32}` (`8 B/kênh`), rồi trọng số đóng gói theo thứ tự `(og, ig, tap 0..8, lane 0..15, ic_in_group 0..15)` (`16 B/lane`).
  - Residual Add: `16 B` `{mul_a_i32, mul_b_i32, add_shift_u64}` (`add_shift_u64` trong `0..31`; `> 31` trả `ERROR_CODE = 3`).

Toàn bộ 92 phép `mul_constant(0.2)` đồng nhất đã được loại bỏ. Kích thước gói 23 RRDB đầy đủ là `16,821,328 B`, khớp `vector_01.npz` (`0/102,144 B` sai khác).

## Bản đồ Workspace cố định (từ `WORKSPACE_BASE`)

Với `pad_w = width + (width % 2)`, `pad_h = height + (height % 2)`, `lr_w = pad_w / 2`, `lr_h = pad_h / 2`, `plane_lr = lr_w * lr_h`, `U = 32 * plane_lr`:
- Dung lượng tối thiểu: `82 * U = 2624 * plane_lr` B (ví dụ `128x64` cần `5,373,952 B`; `112x76` cần `5,583,872 B`).
- Phần cứng tự tính offset các slot bằng dịch bit và cộng (không dùng bảng descriptor): `OFF_FIRST (0)`, `OFF_RRDB (2U)`, `OFF_RDB (4U)`, `OFF_X1..X4 (6U..9U)`, `OFF_TMP (10U)`, `OFF_TAIL_A/B (2U, 10U)`, `OFF_HR_0/1 (18U, 50U)`, `OFF_HR_OUT (32U)`.

## Thanh ghi AXI4-Lite (`0x00..0x3C`)

| Offset | Tên | Quy ước |
|---:|---|---|
| `0x00` | `ID` | Đọc `0x31583252` |
| `0x04` | `CONTROL` | Ghi bit 0 = `1` để `START` khi rảnh (ghi khi `BUSY` trả `SLVERR`) |
| `0x08` | `STATUS` | Bit 0 `BUSY`, bit 1 `DONE`, bit 2 `ERROR` |
| `0x0C` | `IRQ_STATUS` | Bit 0 `irq` mức cao, ghi `1` để xóa (W1C) |
| `0x10` | `ERROR_CODE` | `1`: cấu hình/chồng lấn/`DDR_LOW`; `2`: sai header v4; `3`: gói thiếu/vượt biên, shift > 31 hoặc sai `Cin`/`concat_shift`; `4`: lỗi AXI |
| `0x14` | `LAYER_INDEX` | Số lớp Conv đã hoàn tất (`0..351`) |
| `0x18..0x24` | `MODEL_BASE`, `MODEL_BYTES`, `WORKSPACE_BASE`, `WORKSPACE_BYTES` | Địa chỉ và kích thước căn 8 byte trong `DDR_LOW` (`< 0x8000_0000`) |
| `0x28..0x2C` | `INPUT_BASE`, `OUTPUT_BASE` | Địa chỉ RGB888 vào/ra không chồng lấn trong `DDR_LOW` |
| `0x30..0x3C` | `WIDTH`, `HEIGHT`, `INPUT_STRIDE`, `OUTPUT_STRIDE` | ROI `2..256`; stride tối thiểu `3*W` và `6*W` |

## Kiểm chứng & Kết quả Post-Route Vivado 2025.2

Chạy mô phỏng Vivado XSim (`xvlog` + `xelab` + `xsim`) với fixture `fix_5x3_r1` có sẵn trong repo (không cần PyTorch):

```powershell
# Chạy toàn bộ 3 cấu hình URAM (4096 B, 0 B, 1310720 B)
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
# Chạy negative + positive test trên LOCAL_WORKSPACE_BYTES=4096
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --local-bytes 4096 --burst-beats 16
```

Đóng gói lại `x2plus_v4.bin`, đối chiếu với `vector_01.npz`, hoặc tạo fixture mới (cần `torch`, `numpy`, `pillow`):

```powershell
python ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
python ip/realesrgan_x2plus/pack_x2plus_hw.py fixture --output ip/realesrgan_x2plus/out/fix_custom --width 5 --height 3 --num-rrdb 1
```

Kết quả post-route SoC trên Kria KV260 (`xck26-sfvc784-2LV-c`, Vivado 2025.2, rev 4) cho `R_ESRGAN_ACCELERATOR`:
- Tài nguyên: `32,174` CLB LUTs (`31,941` Logic, `194` LUTRAM, `39` SRL), `38,116` CLB FFs (`0` latch), `40` BRAM (`32` RAMB36E2 + `16` RAMB18E2), `48` URAM288 (`75.00%`), `1,088` DSP48E2 (`87.18%`).
- Timing (`clk_pl_1 = 200.000 MHz`, `292,811` endpoints): `WNS +0.262 ns`, `TNS 0.000 ns`, `WHS +0.014 ns`, `THS 0.000 ns`, `0` vi phạm.
- Báo cáo chi tiết: [`../../Vivado/reports/build_rev4_timing.rpt`](../../Vivado/reports/build_rev4_timing.rpt) và [`../../Vivado/reports/build_rev4_utilization_hier.rpt`](../../Vivado/reports/build_rev4_utilization_hier.rpt).
