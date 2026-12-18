# Tài Liệu Bàn Giao Thiết Kế SoC & IP Tăng Tốc AI (`realesrgan_aes_soc`)

- **Nền tảng đích**: AMD Kria KV260 (`xck26-sfvc784-2LV-c`, Board `xilinx.com:kv260_som:part0:1.4`)
- **Công cụ thiết kế**: Vivado **2025.2**
- **Top Block Design**: `realesrgan_aes_soc` (Top HDL wrapper: `realesrgan_aes_soc_wrapper`)
- **Thành phần chính trên PL**:
  1. **IP Tăng tốc AI Siêu Phân Giải ×2**: `R_ESRGAN_ACCELERATOR` (`doan.local:soc:axi_R_ESRGAN_ACCELERATOR:1.0`, rev 4 — **Real-ESRGAN x2plus INT8, ABI v4**, **200 MHz**).
  2. **IP Mã hóa & Xác thực dữ liệu**: `aes_final_ip_0` (`doan.local:soc:aes_final_ip:1.0`, rev 1 — **AES-256-GCM 6 nhân song song**, **100 MHz**).

Các đường dẫn bên dưới tính từ thư mục `real-esrgan`.

---

## 1. Kiến trúc SoC & Kết nối Hệ thống (`realesrgan_aes_soc`)

Hệ thống sử dụng kiến trúc Zynq UltraScale+ MPSoC (PS ARM Cortex-A53 điều khiển cấu hình qua `M_AXI_HPM0_FPD`; IP AI truy cập trực tiếp DDR4 qua `S_AXI_HPC0_FPD`). Không có chân I/O PL ra ngoài (`realesrgan_aes_soc_wrapper` chỉ có PS + các khối nội bộ PL).

### 1.1. Sơ đồ khối kết nối

```mermaid
flowchart LR
    subgraph PS["zynq_ultra_ps_e_0 (Zynq UltraScale+ MPSoC)"]
        HPM0["M_AXI_HPM0_FPD<br/>(AXI4 128-bit Master, 100 MHz)"]
        HPC0["S_AXI_HPC0_FPD<br/>(AXI4 128-bit Slave, 200 MHz)<br/>DDR_LOW 2 GiB"]
        IRQ["pl_ps_irq0[0:0]"]
        CLK0["pl_clk0 (100 MHz)"]
        CLK1["pl_clk1 (200 MHz)"]
        RSTN["pl_resetn0"]
    end

    subgraph RSTBLK["Reset Domains"]
        RST100["rst (proc_sys_reset)<br/>100 MHz -> peripheral_resetn"]
        RST200["rst_200M (proc_sys_reset)<br/>200 MHz -> peripheral_resetn_200M"]
    end

    SMC["axi_smc<br/>(AXI SmartConnect)<br/>NUM_SI=2, NUM_MI=3<br/>CDC 100 MHz <-> 200 MHz"]

    subgraph PL_AI["R_ESRGAN_ACCELERATOR (200 MHz)"]
        AI_S["S_AXI<br/>(AXI4-Lite 32-bit, 8-bit addr)"]
        AI_M["M_AXI<br/>(AXI4 64-bit Master, 32-bit addr)"]
        AI_IRQ["irq (Level-High)"]
    end

    subgraph PL_AES["aes_final_ip_0 (100 MHz)"]
        AES_S["s00_axi<br/>(AXI4-Lite 32-bit, 16-bit addr)"]
    end

    HPM0 -->|"S00_AXI (100 MHz)"| SMC
    SMC -->|"M00_AXI (200 MHz)<br/>0xA000_0000 (4 KB)"| AI_S
    SMC -->|"M01_AXI (100 MHz)<br/>0xA001_0000 (64 KB)"| AES_S
    AI_M -->|"S01_AXI (200 MHz)"| SMC
    SMC -->|"M02_AXI (200 MHz)<br/>0x0000_0000..0x7FFF_FFFF"| HPC0
    AI_IRQ -->|"sr_irq"| IRQ

    CLK0 --> RST100
    CLK1 --> RST200
    RSTN --> RST100
    RSTN --> RST200
```

### 1.2. Danh sách 6 khối trong Block Design

| Instance | VLNV | Miền xung nhịp | Chức năng & Tham số chính |
|---|---|---|---|
| `zynq_ultra_ps_e_0` | `xilinx.com:ip:zynq_ultra_ps_e:3.5` | PS + `pl_clk0`/`pl_clk1` | CPU Cortex-A53, DDR4 controller, cấp xung 100/200 MHz, nhận `pl_ps_irq0`. |
| `axi_smc` | `xilinx.com:ip:smartconnect:1.0` | `aclk` (100 MHz), `aclk1` (200 MHz) | Chuyển đổi bus width (128b/64b/32b), giao thức (AXI4 <-> AXI4-Lite) và đồng bộ miền xung (CDC). |
| `R_ESRGAN_ACCELERATOR` | `doan.local:soc:axi_R_ESRGAN_ACCELERATOR:1.0` (rev 4) | `pl_clk1` (200 MHz) | `LOCAL_WORKSPACE_BYTES=1310720` (40 URAM288), `PIXELS_PER_CYCLE=4`, `READ_BURST_BEATS=64`. |
| `aes_final_ip_0` | `doan.local:soc:aes_final_ip:1.0` (rev 1) | `pl_clk0` (100 MHz) | AES-256-GCM 6 nhân song song, `C_S00_AXI_DATA_WIDTH=32`, `C_S00_AXI_ADDR_WIDTH=16`. |
| `rst` | `xilinx.com:ip:proc_sys_reset:5.0` | `pl_clk0` (100 MHz) | Tạo `peripheral_resetn` (active-low) cho `axi_smc` và `aes_final_ip_0`. |
| `rst_200M` | `xilinx.com:ip:proc_sys_reset:5.0` | `pl_clk1` (200 MHz) | Tạo `peripheral_resetn_200M` (active-low) cho `R_ESRGAN_ACCELERATOR`. |

### 1.3. Miền Xung nhịp, Reset & Ngắt (Clock / Reset / Interrupt)

| Tín hiệu | Nguồn | Tần số / Mức kích hoạt | Nơi kết nối |
|---|---|---|---|
| `pl_clk0` | `zynq_ultra_ps_e_0` | **100 MHz** (`99.999 MHz`) | `maxihpm0_fpd_aclk`, `axi_smc/aclk`, `aes_final_ip_0/s00_axi_aclk`, `rst/slowest_sync_clk` |
| `pl_clk1` | `zynq_ultra_ps_e_0` | **200 MHz** (`199.998 MHz`) | `saxihpc0_fpd_aclk`, `axi_smc/aclk1`, `R_ESRGAN_ACCELERATOR/aclk`, `rst_200M/slowest_sync_clk` |
| `peripheral_resetn` | `rst` | Active-Low (đồng bộ 100 MHz) | `axi_smc/aresetn`, `aes_final_ip_0/s00_axi_aresetn` |
| `peripheral_resetn_200M` | `rst_200M` | Active-Low (đồng bộ 200 MHz) | `R_ESRGAN_ACCELERATOR/aresetn` |
| `sr_irq` | `R_ESRGAN_ACCELERATOR/irq` | **Level-High** (xóa bằng W1C) | `zynq_ultra_ps_e_0/pl_ps_irq0[0]` (GIC SPI #89, Linux IRQ ID 121; kiểm tra lại trong Device Tree sinh từ `.xsa`) |

> `aes_final_ip_0` không có đường ngắt (IRQ) và không có DMA master; phần mềm sử dụng cơ chế polling thanh ghi `STATUS[0]`.

### 1.4. Bản đồ Địa chỉ Hệ thống (Address Map)

| Master | Giao diện Master | Slave đích | Base Address | High Address | Kích thước | Ghi chú |
|---|---|---|---|---|---|---|
| `zynq_ultra_ps_e_0` | `M_AXI_HPM0_FPD` | `R_ESRGAN_ACCELERATOR/S_AXI` | **`0xA000_0000`** | `0xA000_0FFF` | 4 KB | Thanh ghi điều khiển AI (`0x00`–`0x3C`) |
| `zynq_ultra_ps_e_0` | `M_AXI_HPM0_FPD` | `aes_final_ip_0/s00_axi` | **`0xA001_0000`** | `0xA001_FFFF` | 64 KB | Thanh ghi AES-256-GCM (nội bộ giải mã `0x00`–`0xFC`, alias trong 64 KB) |
| `R_ESRGAN_ACCELERATOR` | `M_AXI` | `zynq_ultra_ps_e_0/S_AXI_HPC0_FPD` (`HPC0_DDR_LOW`) | **`0x0000_0000`** | `0x7FFF_FFFF` | 2 GB | Tất cả buffer DMA (Model, Workspace, Input, Output) **bắt buộc nằm trong `DDR_LOW < 0x8000_0000`** |

---

## 2. Chi tiết IP Tăng Tốc AI: `axi_R_ESRGAN_ACCELERATOR` (ABI v4)

### 2.1. Tổng quan chức năng & Thông số phần cứng
- **Mô hình phần cứng hóa (Hardwired Sequencer)**: Thực thi trọn vẹn mạng `RealESRGAN_x2plus` INT8 cho ảnh RGB888 phóng đại ×2 (`pixel_unshuffle` → `conv_first` → `1..23` khối RRDB → `conv_body` + `trunk_add` → `up1` → `conv_up1` → `up2` → `conv_up2` → `conv_hr` → `conv_last`), cắt viền reflect-pad và ghi ảnh RGB888 ×2 về DDR4 chỉ với **1 lệnh `START` duy nhất**.
- **Độ chính xác**: Bit-exact với mô hình tham chiếu INT8 (`0 / 102.144` byte sai khác trên `vector_01.npz`).
- **Hiệu năng tính toán**: 4 pixel/chu kỳ (`PIXELS_PER_CYCLE=4`), mảng MAC **1.024 DSP48E2** + **64 DSP48E2** cho hậu xử lý/SIMD = **1.088 DSP48E2** tại **200 MHz**.
- **Bộ nhớ nội bộ (On-chip)**:
  - **40 × URAM288** (`LOCAL_WORKSPACE_BYTES = 1.310.720` byte) làm cache workspace cục bộ trên chip, giảm băng thông DDR4.
  - **8 × URAM288** (4 bank Activation) + **32 × RAMB36E2** (16 bank Weight) + **16 × RAMB18E2** (16 bank Output tile) trong Conv Engine.
- **Kích thước ảnh ROI hỗ trợ**: `WIDTH`, `HEIGHT` từ `2` đến `256` pixel cho mỗi lượt gọi (ảnh lớn hơn được phần mềm chia tile có overlap).

### 2.2. Kiến trúc RTL 3 tầng (11 file nguồn trong `ip/realesrgan_x2plus/rtl/`)

```mermaid
flowchart TB
    WRAP["axi_R_ESRGAN_ACCELERATOR.v<br/>(Verilog-2001 Vivado BD Wrapper)"]
    TOP["esrgan_top.sv"]
    CSR["esrgan_csr.sv<br/>AXI4-Lite Slave (0x00..0x3C)<br/>SLVERR lock, W1C IRQ"]
    DMA["esrgan_dma_mem.sv<br/>AXI4 64-bit Master DMA<br/>40x URAM288 Workspace + Prefetch 64x64b"]
    CTRL["esrgan_ctrl.sv<br/>Hardwired Sequencer (0..351 Conv)<br/>DDR_LOW & Overlap Guard + RGB LUTs"]
    SIMD["esrgan_simd_unit.sv<br/>7-stage Residual Add & Nearest x2"]
    CONV["esrgan_conv_engine.sv<br/>3x3 Conv Tile Engine (32x6)"]
    BANKS["esrgan_conv_banks.sv<br/>8 URAM288 + 32 RAMB36 + 16 RAMB18"]
    MAC["esrgan_mac_array.sv<br/>+ 4x esrgan_mac_quad.sv<br/>(4x4x4x16 = 1,024 DSP48E2)"]
    REQ["esrgan_requant_unit.sv<br/>13-stage Requant + LeakyReLU"]

    WRAP --> TOP
    TOP --> CSR
    TOP --> DMA
    TOP --> CTRL
    CTRL --> SIMD
    TOP --> CONV
    CONV --> BANKS
    CONV --> MAC
    CONV --> REQ
```

Danh sách biên dịch/tổng hợp chuẩn nằm tại `ip/realesrgan_x2plus/rtl/rtl_sources.f`:
1. `esrgan_csr.sv` — Giải mã AXI4-Lite tách kênh AW/W, khóa ghi cấu hình khi `BUSY` (`SLVERR`), ngắt `irq` chống glitch (ưu tiên giữ ngắt khi trùng nhịp W1C).
2. `esrgan_dma_mem.sv` — AXI4 Master 64-bit (`SUPPORTS_NARROW_BURST=0`, `READ_BURST_BEATS=64`, bảo vệ biên 4 KiB) + 40 URAM288 (`OREG` 2 nhịp) + prefetch cache 64×64-bit.
3. `esrgan_simd_unit.sv` — Khối cộng dư (Residual Add) 7 tầng pipeline và phóng đại Nearest ×2.
4. `esrgan_conv_banks.sv` — Bộ nhớ đệm 2 nhịp đọc đồng bộ (`URAM OREG` & `BRAM DOA_REG`).
5. `esrgan_mac_quad.sv` & `esrgan_mac_array.sv` — 4 khu MAC (`4 pixel × 4 Cout × 16 Cin` = 256 DSP/khu, tổng 1.024 DSP48E2 có `AREG/BREG/MREG/PREG`).
6. `esrgan_requant_unit.sv` — 13 tầng pipeline (`32×32` requant + `8×32` LeakyReLU phân rã đơn DSP48E2, tách nhịp dịch bit & clamp).
7. `esrgan_conv_engine.sv` — Điều phối tải trọng số, activation, tính tích chập 3×3 theo tile `32×6` và ghi kết quả.
8. `esrgan_ctrl.sv` — Máy trạng thái tuần tự toàn mạng `RealESRGAN_x2plus`, kiểm tra biên `DDR_LOW` & chống chồng lấn vùng nhớ, bảng tra Ingress/Egress RGB LUT.
9. `esrgan_top.sv` — Ghép nối 4 khối lớn (CSR, DMA, Ctrl, Conv).
10. `axi_R_ESRGAN_ACCELERATOR.v` — Wrapper Verilog-2001 có thuộc tính `X_INTERFACE_INFO` cho Vivado Block Design.

### 2.3. Bảng Thanh ghi AXI4-Lite (`R_ESRGAN_ACCELERATOR` — Base `0xA000_0000`)

C header kèm theo: [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h).

| Offset | Tên thanh ghi | Quyền | Reset | Mô tả chi tiết |
|---:|---|---:|---:|---|
| `0x00` | `ID` | RO | `0x31583252` | Magic ID `"R2X1"` (little-endian). Ghi vào trả `SLVERR`. |
| `0x04` | `CONTROL` | WO (đọc `0`) | `0x00000000` | Ghi `bit[0] = 1` để kích hoạt `START` khi rảnh. Ghi khi `BUSY` trả `SLVERR` (`2'b10`). |
| `0x08` | `STATUS` | RO | `0x00000000` | `bit[0]`: `BUSY` (đang chạy), `bit[1]`: `DONE` (sticky), `bit[2]`: `ERROR` (sticky). `DONE`/`ERROR` tự xóa khi có `START` hợp lệ kế tiếp. |
| `0x0C` | `IRQ_STATUS` | RW1C | `0x00000000` | `bit[0]`: trạng thái chân `irq` (mức cao khi `DONE` hoặc `ERROR`). Ghi `1` vào `bit[0]` để xóa ngắt. |
| `0x10` | `ERROR_CODE` | RO | `0x00000000` | `0`: không lỗi; `1`: lỗi cấu hình / chồng lấn / ngoài `DDR_LOW`; `2`: sai header ABI v4; `3`: gói model thiếu dữ liệu / vượt biên / `shift > 31` / sai quy tắc `concat_shift`; `4`: lỗi phản hồi AXI (`BRESP`/`RRESP != OKAY`). |
| `0x14` | `LAYER_INDEX` | RO | `0x00000000` | Số lớp Conv đã hoàn tất (`0..351`, dùng để theo dõi tiến độ/debug). |
| `0x18` | `MODEL_BASE` | RW* | `0x00000000` | Địa chỉ vật lý gói trọng số ABI v4 trong `DDR_LOW` (căn lề 8 byte). |
| `0x1C` | `MODEL_BYTES` | RW* | `0x00000000` | Kích thước gói trọng số (byte, căn lề 8 byte, `>= 544`, 23 RRDB = `16.821.328` byte). |
| `0x20` | `WORKSPACE_BASE` | RW* | `0x00000000` | Địa chỉ vật lý vùng Workspace trong `DDR_LOW` (căn lề 8 byte). |
| `0x24` | `WORKSPACE_BYTES` | RW* | `0x00000000` | Kích thước vùng Workspace (byte, tối thiểu `2624 * ceil(W/2) * ceil(H/2)`). |
| `0x28` | `INPUT_BASE` | RW* | `0x00000000` | Địa chỉ vật lý ảnh đầu vào RGB888 trong `DDR_LOW` (căn lề 8 byte). |
| `0x2C` | `OUTPUT_BASE` | RW* | `0x00000000` | Địa chỉ vật lý ảnh đầu ra RGB888 ×2 trong `DDR_LOW` (căn lề 8 byte). |
| `0x30` | `WIDTH` | RW* | `0x00000000` | Chiều rộng ROI đầu vào (`2..256` pixel). |
| `0x34` | `HEIGHT` | RW* | `0x00000000` | Chiều cao ROI đầu vào (`2..256` pixel). |
| `0x38` | `INPUT_STRIDE` | RW* | `0x00000000` | Stride theo byte của mỗi dòng ảnh vào (tối thiểu `3 * WIDTH`). |
| `0x3C` | `OUTPUT_STRIDE` | RW* | `0x00000000` | Stride theo byte của mỗi dòng ảnh ra (tối thiểu `6 * WIDTH`). |

*\*Ghi vào các thanh ghi `0x18..0x3C` khi `BUSY = 1` sẽ bị từ chối và trả phản hồi AXI `SLVERR`.*

### 2.4. Định dạng Gói Model ABI v4 & Quy tắc Bộ nhớ DDR
Chi tiết byte-level nằm trong [`ip/realesrgan_x2plus/ABI.md`](../ip/realesrgan_x2plus/ABI.md). Tóm tắt:
- **Gói Model (`x2plus_v4.bin`)**: Little-endian, căn lề 8 byte, kích thước chuẩn cho 23 RRDB là **`16.821.328` byte**:
  - `0x000..0x01F` (32 B): Header (`magic = 0x31583252`, `version = 4`, `total_model_bytes`, `num_rrdb = 1..23`).
  - `0x020..0x21F` (512 B): `rgb_input_lut[256]` (`int8`) + `rgb_output_lut[256]` (`uint8`).
  - `0x220..`: Luồng tham số nối tiếp từng lớp Conv (header 32 B + cặp `{bias_i32, coeff_i32}` + weight sắp sẵn) và Residual Add (16 B).
- **Kích thước Workspace tối thiểu**:
  $$\text{pad\_w} = W + (W \bmod 2),\quad \text{pad\_h} = H + (H \bmod 2),\quad \text{plane\_lr} = \frac{\text{pad\_w}}{2} \cdot \frac{\text{pad\_h}}{2}$$
  $$\text{min\_workspace\_bytes} = 2624 \times \text{plane\_lr}$$
  *(Ví dụ: ROI `128×64` cần tối thiểu `5.373.952` byte; ROI `256×256` cần `42.991.616` byte).*
- **Ràng buộc 4 vùng đệm DDR** (`MODEL`, `WORKSPACE`, `INPUT`, `OUTPUT`):
  1. Địa chỉ bắt đầu chia hết cho 8 (`addr % 8 == 0`).
  2. Toàn bộ vùng nằm trong `DDR_LOW` (`base + bytes <= 0x8000_0000`).
  3. 4 vùng nhớ **tuyệt đối không chồng lấn nhau** (phần cứng kiểm tra trước khi chạy; nếu vi phạm sẽ báo `ERROR_CODE = 1`).

### 2.5. Quy trình lập trình chuẩn cho IP AI (Software Flow)
Tham khảo mã mẫu hoàn chỉnh trong [`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py):
1. Đọc `ID` (`0x00`), xác nhận bằng `0x31583252`; đọc `STATUS` (`0x08`), đảm bảo `BUSY == 0`.
2. Cấp phát 4 vùng nhớ vật lý liên tục (CMA / PYNQ `allocate`) trong `DDR_LOW`, căn lề 8 byte, không chồng lấn.
3. Nạp gói model ABI v4 vào `MODEL_BASE` và ảnh RGB888 vào `INPUT_BASE`, sau đó **flush D-Cache** cho cả 2 buffer.
4. Ghi `1` vào `IRQ_STATUS` (`0x0C`) để xóa cờ ngắt cũ (nếu còn).
5. Ghi đầy đủ 10 thanh ghi cấu hình từ `0x18` (`MODEL_BASE`) đến `0x3C` (`OUTPUT_STRIDE`).
6. Ghi `1` vào `CONTROL` (`0x04`) để phát lệnh `START`.
7. Chờ ngắt `pl_ps_irq0` (hoặc polling `IRQ_STATUS[0] == 1`).
8. Đọc `STATUS` (`0x08`), `ERROR_CODE` (`0x10`), `LAYER_INDEX` (`0x14`), sau đó ghi `1` vào `IRQ_STATUS` (`0x0C`) để xóa ngắt.
9. Kiểm tra `STATUS == 0x2` (`DONE = 1, ERROR = 0, BUSY = 0`), **invalidate D-Cache** vùng `OUTPUT_BASE` và đọc ảnh RGB888 ×2 kết quả.

---

## 3. Chi tiết IP Mã hóa Đi cùng SoC: `aes_final_ip_0` (AES-256-GCM)

### 3.1. Kiến trúc phần cứng
- **Thuật toán**: AES-256-GCM chuẩn NIST SP 800-38D (`aes_gcm_top.v`, 10 file nguồn tại `Vivado/ip_repo_realesrgan_aes/aes/src/`).
- **Cấu trúc song song**: 6 nhân AES-256 lockstep xử lý đồng thời `H, J0, Y1, Y2, Y3, Y4`, tạo key schedule on-the-fly, GHASH 64-bit/chu kỳ chạy gối đầu với AES-CTR, và có bộ nhớ cache `Session-Key & H-Subkey` (đạt ~24 chu kỳ cho lần giải mã warm cùng khóa @ 100 MHz).
- **Kích thước gói cố định mỗi lượt gọi**:
  - **Key**: 256-bit (8 thanh ghi 32-bit)
  - **Nonce (IV)**: 96-bit (3 thanh ghi 32-bit)
  - **Plaintext / Ciphertext**: 4 block × 128-bit = **512-bit (64 byte)**
  - **AAD**: **160-bit (20 byte)** (cố định độ dài phần cứng `LEN_BLOCK = {64'd160, 64'd512}`)
  - **Tag**: 128-bit (4 thanh ghi 32-bit)

### 3.2. Bảng Thanh ghi AXI4-Lite (`aes_final_ip_0` — Base `0xA001_0000`)

C header kèm theo: [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h).

> **Lưu ý quan trọng về thứ tự từ (Word Order):**
> Các trường nhiều từ (`KEY`, `NONCE`, `PT1..4`, `AAD`, `CT1..4`, `TAG`, `TAG_RX`) được ghép theo thứ tự **từ địa chỉ thấp chứa bit cao (MSB-first / Big-Endian word order)**, ví dụ `KEY[255:224]` nằm ở `0x00` và `KEY[31:0]` nằm ở `0x1C`.

| Offset | Tên nhóm thanh ghi | Quyền | Số thanh ghi | Mô tả chi tiết |
|---:|---|---:|---:|---|
| `0x00`–`0x1C` | `KEY[0..7]` | RW | 8 | Khóa AES 256-bit: `0x00` = `Key[255:224]` (MSB) … `0x1C` = `Key[31:0]` (LSB). |
| `0x20`–`0x28` | `NONCE[0..2]` | RW | 3 | Nonce 96-bit: `0x20` = `Nonce[95:64]` … `0x28` = `Nonce[31:0]`. |
| `0x2C`–`0x38` | `PT1[0..3]` | RW | 4 | Dữ liệu vào khối 1 (128-bit): `0x2C` = `[127:96]` … `0x38` = `[31:0]` (dùng cho cả Plaintext khi mã hóa và Ciphertext khi giải mã). |
| `0x3C`–`0x48` | `PT2[0..3]` | RW | 4 | Dữ liệu vào khối 2 (128-bit). |
| `0x4C`–`0x58` | `PT3[0..3]` | RW | 4 | Dữ liệu vào khối 3 (128-bit). |
| `0x5C`–`0x68` | `PT4[0..3]` | RW | 4 | Dữ liệu vào khối 4 (128-bit). |
| `0x6C`–`0x7C` | `AAD[0..4]` | RW | 5 | Dữ liệu xác thực bổ sung 160-bit: `0x6C` = `AAD[159:128]` … `0x7C` = `AAD[31:0]`. |
| `0x80` | `CONTROL` | RW | 1 | `bit[0]`: `start` (**bắt cạnh lên `0 -> 1`** tạo xung 1 chu kỳ); `bit[1]`: `mode` (`0` = Encrypt, `1` = Decrypt); `bit[2]`: `soft_rst` (`1` = giữ reset lõi & xóa cờ `done`/`tag_match`). |
| `0x84`–`0x90` | `CT1[0..3]` | RO | 4 | Dữ liệu ra khối 1 (128-bit, Ciphertext khi encrypt / Plaintext khi decrypt). Ghi bị bỏ qua. |
| `0x94`–`0xA0` | `CT2[0..3]` | RO | 4 | Dữ liệu ra khối 2 (128-bit). |
| `0xA4`–`0xB0` | `CT3[0..3]` | RO | 4 | Dữ liệu ra khối 3 (128-bit). |
| `0xB4`–`0xC0` | `CT4[0..3]` | RO | 4 | Dữ liệu ra khối 4 (128-bit). |
| `0xC4`–`0xD0` | `TAG[0..3]` | RO | 4 | Authentication Tag 128-bit do phần cứng tính ra (`0xC4` = `[127:96]` … `0xD0` = `[31:0]`). |
| `0xD4` | `STATUS` | RO | 1 | `bit[0]`: `done` (chốt mức cao cho tới lệnh `start` tiếp theo hoặc `soft_rst`); `bit[1]`: `tag_match` (chốt mức cao khi Tag khớp trong chế độ decrypt); `bit[2]`: trạng thái `soft_rst`. |
| `0xD8`–`0xE4` | `TAG_RX[0..3]` | RW | 4 | Tag 128-bit nhận được để so khớp khi `mode = 1` (Decrypt). |
| `0xE8`–`0xF8` | `SCRATCH[0..4]` | RW | 5 | Thanh ghi dự phòng (`slv_reg58..62`). |
| `0xFC` | `ID_CYCLES` | RW/RO | 1 | Nếu giữ nguyên giá trị reset `0`, đọc ra `{16'hAE52, last_cycles[15:0]}` (Magic `0xAE52` ở 16 bit cao, số chu kỳ thực thi lượt gần nhất ở 16 bit thấp). |

### 3.3. Quy trình lập trình chuẩn cho AES-256-GCM
1. (Tùy chọn kiểm tra kết nối): Đọc `0xFC`, kiểm tra `(val >> 16) == 0xAE52`.
2. Ghi `KEY` (`0x00..0x1C`), `NONCE` (`0x20..0x28`), `PT1..PT4` (`0x2C..0x68`), `AAD` (`0x6C..0x7C`); nếu giải mã (`mode = 1`) ghi thêm `TAG_RX` (`0xD8..0xE4`).
3. Đảm bảo `CONTROL[0] = 0` (ghi `mode << 1`), sau đó ghi `(mode << 1) | 0x1` vào `CONTROL` (`0x80`) để tạo cạnh lên `0 -> 1`.
4. Polling `STATUS` (`0xD4`) cho tới khi `bit[0] == 1` (`done`).
5. Đọc kết quả từ `CT1..CT4` (`0x84..0xC0`), `TAG` (`0xC4..0xD0`), và kiểm tra `STATUS[1]` (`tag_match`) nếu ở chế độ Decrypt.
6. Ghi `0` (hoặc `mode << 1`) vào `CONTROL` (`0x80`) để hạ `bit[0]` về `0` sẵn sàng cho lượt kế tiếp.

---

## 4. Kết quả Tổng hợp & Thực thi Post-Route (`impl_2`, 09/12/2026)

Trích xuất từ các báo cáo Vivado 2025.2 tại `Vivado/project/project.runs/impl_2/`:

### 4.1. Timing (Đạt 100%, 0 lỗi)

| Miền xung nhịp | Tần số đích | WNS | TNS | WHS | THS | Failing Endpoints |
|---|---:|---:|---:|---:|---:|---:|
| `clk_pl_1` (Real-ESRGAN + HPC0) | **200 MHz** (`5.000 ns`) | **+0.262 ns** | `0.000 ns` | **+0.014 ns** | `0.000 ns` | `0` |
| `clk_pl_0` (AES-GCM + HPM0) | **100 MHz** (`10.000 ns`) | **+2.348 ns** | `0.000 ns` | **+0.012 ns** | `0.000 ns` | `0` |

- Tổng số endpoints kiểm tra: `342.065` — `0` failing endpoints, `0` unconstrained endpoints.

### 4.2. Tài nguyên sử dụng (Kria KV260 `xck26-sfvc784-2LV-c`)

| Tài nguyên | Toàn SoC (`realesrgan_aes_soc`) | Tỷ lệ chip | Riêng IP AI (OOC) |
|---|---:|---:|---:|
| **CLB LUTs** | `51.455 / 117.120` | **43.93%** | `31.914` (27.25%) |
| **CLB Flip-Flops** | `56.808 / 234.240` | **24.25%** (0 latches) | `38.045` (16.24%) |
| **Block RAM Tiles** | `40 / 144` (`32 RAMB36 + 16 RAMB18`) | **27.78%** | `40` (27.78%) |
| **URAM288** | `48 / 64` (`40 WS + 8 Act`) | **75.00%** | `48` (75.00%) |
| **DSP48E2** | `1.088 / 1.248` | **87.18%** | `1.088` (87.18%) |

### 4.3. Công suất & DRC / Methodology
- **Tổng công suất ước tính (vectorless)**: **3.490 W** (Static `0.309 W`, Dynamic `3.181 W`: PS8 `2.420 W`, `R_ESRGAN_ACCELERATOR` `0.516 W`, `aes_final_ip_0` `0.139 W`, `axi_smc` `0.107 W`; nhiệt độ tiếp giáp ước tính $T_j = 33.1\,^\circ\text{C}$).
- **DRC Routed**: **0 Errors, 0 Critical Warnings** (22 cảnh báo `DPOP-4` khuyến nghị tối ưu DSP MREG).
- **Methodology Routed**: **0 Errors, 0 Critical Warnings**, **1 Warning (`TIMING-9`: Unknown CDC Logic)** — khuyến nghị bên nhận chạy `report_cdc` trong Vivado nếu cần thẩm định sâu các đường CDC giữa `clk_pl_0` và `clk_pl_1`.
- **Trạng thái kiểm chứng**:
  - IP Real-ESRGAN v4 đã kiểm chứng mô phỏng RTL bit-exact bằng Icarus Verilog (`pack_x2plus_hw.py` + `tb/run_hw_sim.py`).
  - Bitstream tích hợp `realesrgan_aes_soc` (200 MHz + AES-GCM) đã hoàn tất route, đóng timing và xuất `.bit` / `.xsa`; **cần thực hiện bước chạy thử nghiệm (bring-up) trên mạch Kria KV260 thực tế** theo quy trình ở Mục 2.5 và Mục 3.3.

---

## 5. Danh mục File Bàn giao (Phân theo vai trò bên nhận)

### A. Dành cho kỹ sư Phần cứng / FPGA (Hiểu SoC, mở Vivado, chỉnh sửa/tái sử dụng IP)
1. **Tài liệu này**: `HANDOVER.md`
2. **Đặc tả lõi AI v4**: `ip/realesrgan_x2plus/ABI.md`
3. **Vivado Project & Block Design**:
   - `Vivado/project/project.xpr`
   - `Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd`
   - `Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hdl/realesrgan_aes_soc_wrapper.v`
   - `Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/synth/realesrgan_aes_soc.v`
   - `Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bda`
   - `constraints/kv260.xdc`
4. **Kho IP-XACT đóng gói sẵn (kéo thả trực tiếp vào Vivado)**:
   - `Vivado/ip_repo_realesrgan_aes/realesrgan/` (`component.xml` + 11 file RTL trong `src/`)
   - `Vivado/ip_repo_realesrgan_aes/aes/` (`component.xml` + 10 file RTL trong `src/`)
5. **Mã nguồn RTL & Testbench gốc của IP AI**:
   - `ip/realesrgan_x2plus/rtl/` (toàn bộ 11 file theo `rtl_sources.f`)
   - `ip/realesrgan_x2plus/tb/run_hw_sim.py` và `ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv`
6. **Báo cáo hậu thực thi (`impl_2`)**:
   - `Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_timing_summary_routed.rpt`
   - `Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_utilization_placed.rpt`
   - `Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_power_routed.rpt`
   - `Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_drc_routed.rpt`
   - `Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_methodology_drc_routed.rpt`

### B. Dành cho kỹ sư Phần mềm Nhúng / Vitis / PetaLinux / Linux Driver
1. **Hardware Platform XSA**: `Vivado/project/realesrgan_aes_soc_wrapper.xsa`
2. **C Register Header Files**:
   - `handover/realesrgan_regs.h`
   - `handover/aes_gcm_regs.h`
3. **Hardware Handoff & Address Map**:
   - `Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hw_handoff/realesrgan_aes_soc.hwh`
   - `Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bda`

### C. Dành cho kỹ sư AI / PYNQ / Triển khai Demo trên KV260
1. **Bitstream + HWH** *(cần copy chung thư mục và đổi trùng tên gốc trước khi nạp PYNQ, xem Mục 6)*:
   - `Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit`
   - `Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hw_handoff/realesrgan_aes_soc.hwh`
2. **Công cụ đóng gói trọng số & Driver PYNQ**:
   - `ip/realesrgan_x2plus/pack_x2plus_hw.py`
   - `ip/realesrgan_x2plus/run_board.py`
   - `simulation/int8-reference/x2plus_int8_reference.zip`
   - `simulation/int8-reference/vector_01.npz`
   - `docs/REALESRGAN_X2PLUS_INT8_HANDOFF.md`
3. **Bộ số liệu & kết quả kiểm thử thực tế trên phần cứng KV260 (từ thẻ microSD)**:
   - `benchmarks/kv260_sd_card_results/README.md` (tóm tắt đầy đủ Self-Test bit-exact, 9 ảnh 4-Stage AES+AI, speedup `12.52× – 12.78×`)
   - `benchmarks/kv260_sd_card_results/bao_cao_so_lieu.txt` & `benchmarks/kv260_sd_card_results/summary_metrics.csv`
   - `benchmarks/kv260_sd_card_results/output/*` (`*_sr2x_decrypted.png`, `*_compare.png`, `*_aes_encrypted.png`, `*_sr2x.kvec`)

---

## 6. Checklist Các Bước Nên Làm Trước Khi Nén Gửi Gói Bàn Giao

> **Lưu ý repo bàn giao GitHub:** Trong repository bàn giao này (`realesrgan-aes-kv260-soc`), thư mục `Vivado/` (bao gồm `.xpr`, `.bd`, `.bit`, `.xsa`, `.hwh`, `ip_repo_realesrgan_aes/`) và `benchmarks/kv260_sd_card_results/` **đã được lưu trực tiếp trong Git**; riêng `image.ub` (~58 MB) được gắn trong GitHub Release `v1.0.0`. Nếu muốn xuất thêm gói rời hoặc tái tạo BD sạch, có thể dùng các lệnh Tcl bên dưới:

1. **Xuất sơ đồ Block Design ra PDF** (trong Vivado Tcl Console sau khi mở `realesrgan_aes_soc.bd`):
   ```tcl
   write_bd_layout -format pdf -orientation landscape handover/realesrgan_aes_soc_diagram.pdf
   ```
2. **Xuất script Tcl tái dựng Block Design** (để bên nhận có thể tái dựng sạch sẽ trên máy khác):
   ```tcl
   write_bd_tcl -force handover/realesrgan_aes_soc.tcl
   ```
3. **Chuẩn hóa cặp file PYNQ trùng tên gốc** (trong PowerShell):
   ```powershell
   Copy-Item "Vivado\project\project.runs\impl_2\realesrgan_aes_soc_wrapper.bit" "handover\realesrgan_aes_soc.bit"
   Copy-Item "Vivado\project\project.gen\realesrgan_aes_soc\bd\realesrgan_aes_soc\hw_handoff\realesrgan_aes_soc.hwh" "handover\realesrgan_aes_soc.hwh"
   ```
4. **Đóng gói sẵn file trọng số ABI v4 (`16.821.328` byte)**:
   ```powershell
   python ip/realesrgan_x2plus/pack_x2plus_hw.py verify
   python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output handover/x2plus_v4.bin
   ```
