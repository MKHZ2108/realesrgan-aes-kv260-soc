# ABI Real-ESRGAN x2plus INT8 (Hardwired Hardware v4)

ARM nạp một gói tham số tuần tự (không phụ thuộc kích thước ROI) vào DDR, cấu hình các thanh ghi địa chỉ/kích thước DMA và ghi `START` một lần. Phần cứng tự tuần tự hóa toàn bộ mạng `RealESRGAN_x2plus` (`pixel_unshuffle` → `conv_first` → `1..23` khối RRDB → `conv_body` + `trunk_add` → `up1` → `conv_up1` → `up2` → `conv_up2` → `conv_hr` → `conv_last`), cắt viền reflect-pad, ánh xạ RGB888 ×2 ghi về DDR theo gói 64-bit và phát `irq` sau phản hồi AXI `BVALID` cuối cùng.

## Kiến trúc RTL hiện hành (11 file, phân cấp 3 tầng)

Top tích hợp Vivado Block Design giữ nguyên tên [`axi_R_ESRGAN_ACCELERATOR`](rtl/axi_R_ESRGAN_ACCELERATOR.v) (`LOCAL_WORKSPACE_BYTES=1310720` — `0` để tắt hoặc bội số của `8` trong trần số học `0..16777216`, thực tế phụ thuộc số URAM của chip đích: trên KV260 tối đa 56 URAM = `1.835.008` byte, khuyến nghị 40 URAM = `1.310.720` byte; `PIXELS_PER_CYCLE=4` — cố định theo datapath 4 pixel; `READ_BURST_BEATS=64` — `1..256`), bọc quanh [`esrgan_top`](rtl/esrgan_top.sv) gồm 4 khối chính:

1. **[`esrgan_csr`](rtl/esrgan_csr.sv)**: Giao diện AXI4-Lite slave (`0x00..0x3C`), giải mã tách kênh `AW`/`W`, thanh ghi ngắt `irq` chống glitch (ưu tiên giữ ngắt khi trùng nhịp W1C), khóa cấu hình khi `busy` (`SLVERR`).
2. **[`esrgan_dma_mem`](rtl/esrgan_dma_mem.sv)**: Giao diện AXI4 Master 64-bit (`SUPPORTS_NARROW_BURST=0`) + tầng chốt giải mã `S_DEC` + 40 khối URAM288 nội bộ (`LOCAL_WORKSPACE_BYTES`, đọc 2 nhịp `OREG`) + bộ đệm đọc trước 64×64-bit chống vượt biên 4 KiB và tách tag RGB/Model.
3. **[`esrgan_ctrl`](rtl/esrgan_ctrl.sv)** + **[`esrgan_simd_unit`](rtl/esrgan_simd_unit.sv)**: Bộ đếm phần cứng quét đúng cấu trúc mạng `RealESRGAN_x2plus`, kiểm tra biên `DDR_LOW` (`<= 0x8000_0000`) & chống chồng lấn qua pipeline nhiều nhịp `ST_CFG`, bảng tra Ingress/Egress RGB LUT trên Distributed RAM (`194 RAMD64E`, nạp 1 byte/nhịp) và SIMD `Add` 7 tầng + `Nearest ×2`.
4. **[`esrgan_conv_engine`](rtl/esrgan_conv_engine.sv)**: Engine tích chập 3×3 theo tile `32×6` gồm 4 khối con (kèm 4 tầng đệm `b0..b3` từ RAM đến 4 khu MAC):
   - [`esrgan_conv_banks`](rtl/esrgan_conv_banks.sv): Đọc đồng bộ 2 nhịp kích hoạt phần cứng `URAM OREG` và `BRAM DOA_REG` cho 4 bank Activation URAM (`8` URAM288), 16 bank Weight BRAM (`32` RAMB36), 16 bank Output tile BRAM (`16` RAMB18).
   - [`esrgan_mac_array`](rtl/esrgan_mac_array.sv) + 4×[`esrgan_mac_quad`](rtl/esrgan_mac_quad.sv): Tách thành 4 khu `4 pixel × 4 Cout × 16 Cin` (`4 × 256 = 1.024` DSP48E2 với `AREG/BREG/MREG/PREG`), có trạm chốt `q_act_vec` riêng từng khu và đọc tổng psum 2 tầng thanh ghi (`quad_psum` → `psum_sel`).
   - [`esrgan_requant_unit`](rtl/esrgan_requant_unit.sv): Bộ chuẩn hóa 13 tầng pipeline (`32×32` + `8×32` LeakyReLU phân rã đơn DSP48E2, tách riêng nhịp dịch bit và bão hòa clamp).

Danh sách nguồn biên dịch/tổng hợp nằm tại [rtl_sources.f](rtl/rtl_sources.f) (11 file đã kiểm chứng trước khi đóng gói IP).

## Định dạng gói tham số tuần tự (ABI v4, căn lề 8 byte)

Toàn bộ dữ liệu trong gói sử dụng little-endian và căn lề 8 byte để DMA nạp thẳng theo luồng tăng dần:

1. **Header (`0x000..0x01F`, 32 byte = 4 từ 64-bit)**:
   - `0x000`: `[31:0] magic = 0x31583252` (`R2X1`), `[63:32] version = 4`
   - `0x008`: `[31:0] total_model_bytes` (căn lề 8 byte, `>= 544` và `<= model_bytes`, làm biên đọc cứng cho luồng tham số; lượt prefetch khởi động bị giới hạn chặt trong 32 byte header `model_base + 32` trước khi mở tới `model_base + total_model_bytes`, phần cứng không tra cache hay phát AXI AR vượt biên này), `[63:32] num_rrdb` (`1..23`, mặc định `23` cho `RealESRGAN_x2plus`)
   - `0x010..0x01F`: dự phòng `0`
2. **Bảng tra RGB (`0x020..0x21F`, 512 byte)**:
   - `0x020..0x11F`: `rgb_input_lut[0..255]` (`int8` trong `[0, 127]`)
   - `0x120..0x21F`: `rgb_output_lut[0..255]` (`uint8` theo chỉ số `val_i8 + 128`)
3. **Luồng tham số nối tiếp từ `0x220`** (mỗi lớp nối tiếp nhau đúng thứ tự mạng):
   - **Mỗi lớp Conv**:
     - Header Conv `32 byte`: `conv_shift` (`0..31`), `leaky_shift` (`0` nếu tuyến tính, `1..31` khi bật Leaky ReLU), `concat_shift` (bắt buộc `0` cho lớp 1 nguồn với `Cin <= 64`, bắt buộc `1..31` cho các lớp RDB nhiều nguồn `Cin > 64`), `leaky_pos`, `leaky_neg`, `concat_mul[0..4]` (mọi sai lệch miền hoặc sai quy tắc 2 chiều theo `Cin` trả `ERROR_CODE = 3`)
     - `Cout_padded16` cặp `{bias_i32, coeff_i32}` (`8 byte/kênh`)
     - Trọng số sắp sẵn theo thứ tự `(og, ig, tap 0..8, lane 0..15, ic_in_group 0..15)` (`16 byte` cho mỗi lane)
   - **Mỗi lớp Residual Add**: `16 byte` gồm `{mul_a_i32, mul_b_i32, add_shift_u64}` (`add_shift_u64` nằm trong `0..31`; giá trị `> 31` trả `ERROR_CODE = 3`).

Toàn bộ `92` lớp `mul_constant(0.2)` (vốn là phép nhân `×1.0` giữ nguyên bit) đã được loại bỏ khỏi luồng chạy; kích thước gói 23 RRDB đầy đủ là **`16.821.328` byte**, khớp bit-exact với `vector_01.npz` (`0/102.144` byte sai khác).

## Bản đồ Workspace cố định (từ `WORKSPACE_BASE`)

Với `pad_w = width + (width % 2)`, `pad_h = height + (height % 2)`, `lr_w = pad_w / 2`, `lr_h = pad_h / 2`, `plane_lr = lr_w * lr_h`, `U = 32 * plane_lr`:

- Kích thước workspace tối thiểu: `82 * U = 2624 * plane_lr` byte (ví dụ `128×64` ROI cần `5.373.952` byte; `112×76` ROI cần `5.583.872` byte).
- Phần cứng tự định tuyến các slot `OFF_FIRST (0)`, `OFF_RRDB (2U)`, `OFF_RDB (4U)`, `OFF_X1..X4 (6U..9U)`, `OFF_TMP (10U)`, `OFF_TAIL_A/B (2U, 10U)`, `OFF_HR_0/1 (18U, 50U)`, `OFF_HR_OUT (32U)` hoàn toàn bằng dịch bit và cộng — không cần bảng descriptor tensor.

## Thanh ghi AXI4-Lite (`0x00..0x3C`)

| Offset | Tên | Quy ước |
|---:|---|---|
| `0x00` | `ID` | Đọc `0x31583252` |
| `0x04` | `CONTROL` | Ghi bit 0 = `1` để `START` khi rảnh (ghi khi `BUSY` trả `SLVERR`) |
| `0x08` | `STATUS` | Bit 0 `BUSY`, bit 1 `DONE`, bit 2 `ERROR` |
| `0x0c` | `IRQ_STATUS` | Bit 0 `irq` mức cao, ghi `1` để xóa (W1C) |
| `0x10` | `ERROR_CODE` | `1`: cấu hình/chồng lấn/`DDR_LOW`, `2`: sai header v4, `3`: gói model thiếu dữ liệu/vượt biên, trường shift > 31 hoặc `concat_shift` sai theo số nguồn (`Cin <= 64` phải là `0`, `Cin > 64` phải là `1..31`), `4`: lỗi AXI |
| `0x14` | `LAYER_INDEX` | Số lớp Conv đã hoàn tất (`0..351`) |
| `0x18..0x24` | `MODEL_BASE/BYTES`, `WORKSPACE_BASE/BYTES` | Địa chỉ và kích thước căn 8 byte trong `DDR_LOW` (`< 0x8000_0000`) |
| `0x28..0x2c` | `INPUT_BASE`, `OUTPUT_BASE` | Địa chỉ RGB888 vào/ra trong `DDR_LOW` (không chồng lấn) |
| `0x30..0x3c` | `WIDTH`, `HEIGHT`, `INPUT_STRIDE`, `OUTPUT_STRIDE` | ROI `2..256`, stride tối thiểu `3*W` và `6*W` |

## Kiểm chứng & Kết quả tổng hợp Vivado 2025.2

### 1. Đóng gói trọng số & Mô phỏng RTL bằng Vivado XSim

Chạy trực tiếp bộ mô phỏng Vivado XSim (`xvlog` + `xelab` + `xsim`) với fixture `fix_5x3_r1` đi kèm sẵn trong repo (không cần cài PyTorch hay phần mềm ngoài):

```powershell
# Chạy kiểm chứng toàn bộ 3 cấu hình URAM (4096 B, 0 B, 1.310.720 B) trên Vivado XSim
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only

# Chạy cả negative test + positive test trên cấu hình LOCAL_WORKSPACE_BYTES=4096
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --local-bytes 4096 --burst-beats 16
```

Nếu muốn tự đóng gói lại `x2plus_v4.bin`, đối chiếu bit-exact với `vector_01.npz`, hoặc sinh thêm fixture mô phỏng (yêu cầu `torch`, `numpy`, `pillow`):

```powershell
# Đối chiếu toàn mạng 23 RRDB (16.821.328 byte) với reference/vector_01.npz
python ip/realesrgan_x2plus/pack_x2plus_hw.py verify

# Đóng gói model thực tế cho thẻ nhớ KV260
python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin

# Tạo fixture mô phỏng kích thước tùy ý
python ip/realesrgan_x2plus/pack_x2plus_hw.py fixture --output ip/realesrgan_x2plus/out/fix_custom --width 5 --height 3 --num-rrdb 1
```

### 2. Kết quả Post-Route SoC tích hợp trên Kria KV260 (`xck26-sfvc784-2LV-c`, Vivado 2025.2, rev 4)

- **Tài nguyên của riêng `R_ESRGAN_ACCELERATOR` (trong SoC hoàn chỉnh)**:
  - **CLB LUTs**: `32.174` (`31.941` Logic, `194` LUTRAM, `39` SRL) · **CLB FFs**: `38.116` (`0` latch)
  - **Block RAM Tiles**: `40` (`32 RAMB36E2 + 16 RAMB18E2`) · **URAM288**: `48` (`75,00%`) · **DSP48E2**: `1.088` (`87,18%`)
- **Post-Route Timing trên miền xung `clk_pl_1 = 200,000 MHz` (`292.811` endpoints)**:
  - **WNS = `+0,262 ns`**, TNS = `0,000 ns`, **WHS = `+0,014 ns`**, THS = `0,000 ns`, **0** vi phạm timing.
- Chi tiết báo cáo hệ thống xem tại [`Vivado/reports/build_rev4_timing.rpt`](../../Vivado/reports/build_rev4_timing.rpt) và [`Vivado/reports/build_rev4_utilization_hier.rpt`](../../Vivado/reports/build_rev4_utilization_hier.rpt).
