# Tài liệu Bàn giao SoC (`realesrgan_aes_soc`)

> Ngôn ngữ: [English](SOC_HANDOVER.en.md) | **Tiếng Việt**

- **Phần cứng đích**: AMD Kria KV260 (`xck26-sfvc784-2LV-c`, board `xilinx.com:kv260_som:part0:1.4`), Vivado **2025.2**
- **Block Design / Top HDL**: `realesrgan_aes_soc` / `realesrgan_aes_soc_wrapper`
- **Hai IP chính trên PL**:
  1. `R_ESRGAN_ACCELERATOR` (`doan.local:soc:axi_R_ESRGAN_ACCELERATOR:1.0`, rev 4 — Real-ESRGAN x2plus INT8 ABI v4 @ **200 MHz**)
  2. `aes_final_ip_0` (`doan.local:soc:aes_final_ip:1.0`, rev 1 — AES-256-GCM 6 nhân song song @ **100 MHz**)

## 1. Thành phần Block Design, Xung nhịp & Bản đồ Địa chỉ

6 khối trong `realesrgan_aes_soc`:
- `zynq_ultra_ps_e_0`: ARM Cortex-A53 + bộ điều khiển DDR4, cấp `pl_clk0` (100 MHz), `pl_clk1` (200 MHz), `pl_resetn0`, nhận ngắt `pl_ps_irq0[0]` (GIC SPI #89, Linux IRQ ID 121).
- `axi_smc`: Dual-clock SmartConnect (`aclk` 100 MHz, `aclk1` 200 MHz), `NUM_SI=2`, `NUM_MI=3` (chuyển độ rộng bus và đồng bộ miền xung).
- `R_ESRGAN_ACCELERATOR`: 200 MHz (`LOCAL_WORKSPACE_BYTES=1310720`, `PIXELS_PER_CYCLE=4`, `READ_BURST_BEATS=64`).
- `aes_final_ip_0`: 100 MHz (không có IRQ và DMA; phần mềm polling `STATUS[0]`).
- `rst` / `rst_200M`: hai khối `proc_sys_reset` tạo reset active-low cho miền 100 MHz và 200 MHz.

| Master | Slave đích | Base Address | Range | Ghi chú |
|---|---|---:|---:|---|
| `zynq_ultra_ps_e_0/M_AXI_HPM0_FPD` | `R_ESRGAN_ACCELERATOR/S_AXI` | `0xA000_0000` | `4 KB` | Thanh ghi CSR `0x00..0x3C` |
| `zynq_ultra_ps_e_0/M_AXI_HPM0_FPD` | `aes_final_ip_0/s00_axi` | `0xA001_0000` | `64 KB` | Giải mã nội bộ `0x00..0xFC` |
| `R_ESRGAN_ACCELERATOR/M_AXI` | `HPC0_DDR_LOW` | `0x0000_0000` | `2 GB` | Mọi buffer DMA bắt buộc nằm trong `DDR_LOW < 0x8000_0000` |

## 2. Thanh ghi `R_ESRGAN_ACCELERATOR` (`0xA000_0000`)

C header: [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h). Chi tiết RTL và định dạng gói binary: [`ip/realesrgan_x2plus/ABI.md`](../ip/realesrgan_x2plus/ABI.md).

| Offset | Thanh ghi | Quyền | Mô tả |
|---:|---|---:|---|
| `0x00` | `ID` | RO | Đọc ra `0x31583252` (`R2X1`); ghi vào trả `SLVERR` |
| `0x04` | `CONTROL` | WO | Ghi `bit[0]=1` để `START` khi rảnh (ghi lúc `BUSY=1` trả `SLVERR`) |
| `0x08` | `STATUS` | RO | `bit[0]` BUSY, `bit[1]` DONE (sticky), `bit[2]` ERROR (sticky) |
| `0x0C` | `IRQ_STATUS` | RW1C | `bit[0]` phản ánh `irq` (cao khi DONE/ERROR); ghi `1` để xóa |
| `0x10` | `ERROR_CODE` | RO | `0` OK, `1` lỗi cấu hình/chồng lấn/`DDR_LOW`, `2` sai header v4, `3` thiếu model/vượt biên/shift/`concat_shift`, `4` lỗi AXI |
| `0x14` | `LAYER_INDEX` | RO | Số lớp Conv đã xong (`0..351`) |
| `0x18..0x1C` | `MODEL_BASE`, `MODEL_BYTES` | RW* | Địa chỉ & kích thước căn 8 byte (`>= 544`, 23 RRDB = `16,821,328 B`) |
| `0x20..0x24` | `WORKSPACE_BASE`, `WORKSPACE_BYTES` | RW* | Workspace căn 8 byte, tối thiểu `2624 * ceil(W/2) * ceil(H/2)` B |
| `0x28..0x2C` | `INPUT_BASE`, `OUTPUT_BASE` | RW* | Buffer RGB888 vào/ra căn 8 byte, không chồng lấn trong `DDR_LOW` |
| `0x30..0x3C` | `WIDTH`, `HEIGHT`, `INPUT_STRIDE`, `OUTPUT_STRIDE` | RW* | ROI `2..256`, stride tối thiểu `3*W` và `6*W` |

*\*Ghi `0x18..0x3C` khi `BUSY=1` sẽ bị từ chối với phản hồi AXI `SLVERR`.*

Luồng gọi phần mềm ([`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py)): đọc `ID` & kiểm tra `BUSY==0` -> cấp phát 4 vùng nhớ 8B-aligned không chồng lấn trong `DDR_LOW` -> nạp `x2plus_v4.bin` & ảnh RGB -> flush D-cache -> ghi `1` xóa `IRQ_STATUS` -> ghi `0x18..0x3C` -> ghi `CONTROL=1` -> chờ IRQ hoặc poll `IRQ_STATUS[0]` -> kiểm tra `STATUS==0x2`, xóa `IRQ_STATUS`, invalidate D-cache vùng Output.

## 3. Thanh ghi `aes_final_ip_0` (`0xA001_0000`)

C header: [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h). Mỗi lượt xử lý cố định: **256-bit Key**, **96-bit Nonce**, **512-bit (64 B) Data (`PT1..4` / `CT1..4`)**, **160-bit (20 B) AAD**, **128-bit Tag** (~45 chu kỳ/block lần đầu, ~24 chu kỳ cùng khóa @ 100 MHz). Thứ tự từ đa thanh ghi xếp theo **MSB trước** (ví dụ `0x00 = Key[255:224]`).

| Offset | Nhóm thanh ghi | Quyền | Số từ | Ghi chú |
|---:|---|---:|---:|---|
| `0x00..0x1C` | `KEY[0..7]` | RW | 8 | Khóa 256-bit (`0x00` MSB .. `0x1C` LSB) |
| `0x20..0x28` | `NONCE[0..2]` | RW | 3 | IV 96-bit |
| `0x2C..0x68` | `PT1..PT4` | RW | 16 | 4 block 128-bit đầu vào (`PT` khi mã hóa, `CT` khi giải mã) |
| `0x6C..0x7C` | `AAD[0..4]` | RW | 5 | Header xác thực 160-bit |
| `0x80` | `CONTROL` | RW | 1 | `bit[0]` `start` (cạnh lên `0->1`), `bit[1]` `mode` (`0`=Enc, `1`=Dec), `bit[2]` `soft_rst` |
| `0x84..0xC0` | `CT1..CT4` | RO | 16 | 4 block 128-bit đầu ra |
| `0xC4..0xD0` | `TAG[0..3]` | RO | 4 | GMAC Tag 128-bit phần cứng tính |
| `0xD4` | `STATUS` | RO | 1 | `bit[0]` `done`, `bit[1]` `tag_match`, `bit[2]` `soft_rst` |
| `0xD8..0xE4` | `TAG_RX[0..3]` | RW | 4 | Tag kỳ vọng để đối chiếu khi `mode=1` |
| `0xE8..0xF8` | `SCRATCH[0..4]` | RW | 5 | Thanh ghi dự phòng |
| `0xFC` | `ID_CYCLES` | RO/RW | 1 | Giá trị reset `0` trả về `{16'hAE52, last_cycles[15:0]}` |

Thứ tự gọi: ghi `KEY`, `NONCE`, `PT1..4`, `AAD` (+ `TAG_RX` nếu giải mã) -> đảm bảo `CONTROL[0]=0` -> ghi `(mode << 1) | 1` vào `CONTROL` -> poll `STATUS[0]==1` -> đọc `CT1..4`, `TAG`, `STATUS[1]` -> ghi `(mode << 1)` để hạ `start`.

## 4. Kết quả Thực thi (`impl_2`, Vivado 2025.2)

- **Timing (`342,065` endpoints)**: `clk_pl_1` (200 MHz) `WNS = +0.262 ns`, `WHS = +0.014 ns`; `clk_pl_0` (100 MHz) `WNS = +2.348 ns`, `WHS = +0.012 ns` (0 lỗi).
- **Tài nguyên**: LUT `51,455` (`43.93%`), FF `56,808` (`24.25%`), BRAM `40` (`27.78%`), URAM `48` (`75.00%`), DSP48E2 `1,088` (`87.18%`).
- **Công suất & DRC**: Ước tính `3.490 W` ($T_j = 33.1\,^\circ\text{C}$), 0 lỗi DRC/Methodology (1 cảnh báo `TIMING-9` tại SmartConnect CDC 100/200 MHz).
- **Kiểm chứng**: Đã chạy đạt bit-exact cả trên Vivado XSim (`ip/realesrgan_x2plus/tb/run_xsim_hw.py`) lẫn board thật KV260 ([`benchmarks/kv260_sd_card_results/`](../benchmarks/kv260_sd_card_results/README.vi.md)).

## 5. Danh mục File Bàn giao

- **FPGA / Vivado**: [`Vivado/project/project.xpr`](../Vivado/project/project.xpr), [`realesrgan_aes_soc.bd`](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd), [`Vivado/ip_repo_realesrgan_aes/`](../Vivado/ip_repo_realesrgan_aes/), [`ip/realesrgan_x2plus/rtl/`](../ip/realesrgan_x2plus/rtl/), [`ip/realesrgan_x2plus/tb/run_xsim_hw.py`](../ip/realesrgan_x2plus/tb/run_xsim_hw.py), [`constraints/kv260.xdc`](../constraints/kv260.xdc), [`Vivado/project/project.runs/impl_2/`](../Vivado/project/project.runs/impl_2/).
- **Embedded / Linux / Vitis**: [`Vivado/hw_export/realesrgan_aes_soc_wrapper.xsa`](../Vivado/hw_export/realesrgan_aes_soc_wrapper.xsa), [`realesrgan_aes_soc.hwh`](../Vivado/hw_export/realesrgan_aes_soc.hwh), [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h), [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h).
- **AI / PYNQ / Demo KV260**: [`Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit`](../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit), [`ip/realesrgan_x2plus/pack_x2plus_hw.py`](../ip/realesrgan_x2plus/pack_x2plus_hw.py), [`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py), [`ip/realesrgan_x2plus/reference/`](../ip/realesrgan_x2plus/reference/), [`benchmarks/kv260_sd_card_results/`](../benchmarks/kv260_sd_card_results/README.vi.md).
