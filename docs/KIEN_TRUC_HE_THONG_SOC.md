# Kiến trúc Hệ thống SoC Dual-Clock (Real-ESRGAN x2plus INT8 + AES-256-GCM)

Tài liệu mô tả chi tiết kiến trúc phần cứng/phần mềm của hệ thống **Secure AI Super-Resolution SoC** trên chip **AMD Zynq UltraScale+ MPSoC (`xck26-sfvc784-2LV-c`, Kria KV260)**.

---

## 1. Sơ đồ khối kiến trúc Dual-Clock SoC

Hệ thống tách biệt hai miền xung nhịp trên **AXI SmartConnect (`axi_smc`, `NUM_CLKS=2`)** để IP AI đạt tần số cao **200 MHz** mà không gây áp lực timing lên IP mã hóa **AES-256-GCM (100 MHz)**:

```mermaid
flowchart LR
    subgraph PS["Zynq UltraScale+ MPSoC PS (ARM Cortex-A53 + Linux)"]
        HPM0["M_AXI_HPM0_FPD<br/>(AXI4 Master Control)"]
        HPC0["S_AXI_HPC0_FPD<br/>(64-bit DMA -> DDR_LOW)"]
        CLK0["pl_clk0: 100 MHz"]
        CLK1["pl_clk1: 200 MHz"]
        IRQ["pl_ps_irq0"]
    end

    SMC["axi_smc<br/>(AXI SmartConnect 2-Clock)<br/>S00=HPM0, S01=SR_DMA<br/>M00=SR_CSR, M01=AES, M02=HPC0"]

    subgraph PL100["Miền xung 100 MHz (clk_pl_0)"]
        AES["aes_final_ip_0<br/>AES-256-GCM + GMAC Tag<br/>Base: 0xA001_0000 (64 KB)"]
    end

    subgraph PL200["Miền xung 200 MHz (clk_pl_1)"]
        SR["R_ESRGAN_ACCELERATOR<br/>Real-ESRGAN x2plus INT8 (rev 4)<br/>Base: 0xA000_0000 (4 KB)<br/>1,088 DSP48E2 | 48 URAM | 40 BRAM"]
    end

    HPM0 -->|ps_control| SMC
    SMC -->|sr_control| SR
    SMC -->|aes_control| AES
    SR -->|sr_dma 64-bit| SMC
    SMC -->|ddr_access| HPC0
    SR -->|sr_irq| IRQ
```

---

## 2. Bản đồ địa chỉ AXI & Phân vùng bộ nhớ DDR

### 2.1 Bản đồ địa chỉ trên Block Design (`realesrgan_aes_soc.bd`)

| Master | Slave / Target | Offset | Range | Ghi chú |
|---|---|---:|---:|---|
| `zynq_ultra_ps_e_0/Data` | `R_ESRGAN_ACCELERATOR/S_AXI` | `0xA000_0000` | `4 KB` | Thanh ghi CSR 0x00..0x3C (`clk_pl_1` 200 MHz) |
| `zynq_ultra_ps_e_0/Data` | `aes_final_ip_0/s00_axi` | `0xA001_0000` | `64 KB` | Thanh ghi điều khiển AES-256-GCM (`clk_pl_0` 100 MHz) |
| `R_ESRGAN_ACCELERATOR/M_AXI` | `zynq_ultra_ps_e_0/SAXIGP0/HPC0_DDR_LOW` | `0x0000_0000` | `2 GB` | DMA đọc gói trọng số/ảnh & ghi kết quả vào `DDR_LOW` |

> **Sparse Connectivity (Bảo vệ truy cập chéo)**: `R_ESRGAN_ACCELERATOR/M_AXI` bị chặn truy cập vào vùng thanh ghi CSR của chính nó, thanh ghi AES và `DDR_HIGH`/`OCM`/`QSPI`. Mọi kiểm tra biên địa chỉ `< 0x8000_0000` cũng được thực thi ngay trong RTL (`ERROR_CODE = 1`).

### 2.2 Vùng nhớ DMA liên tục (`system-user.dtsi`)

Trong [`kv260_sd_deploy/petalinux_kieu1/system-user.dtsi`](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi):

- **`reserved-memory` (`esrgan_dma_pool@6c000000`)**: Dành riêng **64 MB** liên tục trong `DDR_LOW` (`0x6C00_0000` – `0x6FFF_FFFF`, cờ `no-map`) để driver Python (`hw_driver.py`) ánh xạ trực tiếp qua `/dev/mem` (`O_SYNC`, căn lề ghi/đọc 64-byte / 32-bit và xóa trắng 4 KB-aligned an toàn trên ARM64) cho Model (`x2plus_v4.bin` ~16.8 MB), Workspace DDR, Input Buffer và Output Buffer.
- **Tài nguyên Linux & PL**: Bật `uart1` (`ttyPS0 @ 115200`), `sdhci1` (`mmc0`), `gem3` Gigabit Ethernet (`DP83867 PHY`), `fclk` giữ `pl_clk0 = 100 MHz` và `pl_clk1 = 200 MHz` luôn hoạt động.

---

## 3. Luồng xử lý bảo mật End-to-End 4 chặng

Được cài đặt trong [`kv260_sd_deploy/sd_card_root/demo/hw_driver.py`](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py) và [`kv260_sd_deploy/sd_card_root/demo/kv260_demo.py`](../kv260_sd_deploy/sd_card_root/demo/kv260_demo.py) (đầu vào chỉ cần ảnh `.png` bình thường trong `demo/images/`):

1. **Stage 1 — Mã hóa SW đầu vào & Giải mã/Xác thực HW (`aes_final_ip_0 @ 0xA001_0000`)**:
   - Ảnh `.png` được mã hóa phần mềm kèm Nonce ngẫu nhiên, sau đó nạp qua IP phần cứng `AES-256-GCM` để giải mã và xác thực **128-bit GMAC Tag**; driver đối chiếu Tag từng byte. **Nếu sai khóa hoặc sai dù chỉ 1 bit dữ liệu, Stage 2 bị chặn hoàn toàn (fail-closed).**
2. **Stage 2 — Tăng tốc AI & Xóa trắng DDR (`R_ESRGAN_ACCELERATOR @ 0xA000_0000`)**:
   - Ảnh giải mã được nạp vào vùng DDR Input; phần cứng Real-ESRGAN thực thi tuần tự **352 lớp tích chập + 279 LeakyReLU + 93 Residual Add** (`23` khối RRDB, INT8 bit-exact).
   - Ngay sau khi xuất kết quả ×2, vùng đệm bản rõ trong DDR được **xóa trắng (zeroize căn lề 4 KB)**.
3. **Stage 3 — Mã hóa lại ảnh siêu phân giải (`aes_final_ip_0 @ 0xA001_0000`)**:
   - Ảnh đầu ra ×2 được mã hóa lại ngay trên phần cứng AES-256-GCM kèm Tag 128-bit mới, xuất `*_sr2x.kvec` và ảnh nhiễu `*_aes_encrypted.png`.
4. **Stage 4 — Giải mã kiểm chứng đầu ra (`aes_gcm_ref.py`)**:
   - Giải mã `*_sr2x.kvec` thành ảnh rõ nét `*_sr2x_decrypted.png` để mở xem trực tiếp, đồng thời tự động ghi số liệu đo vào `demo/output/bao_cao_so_lieu.txt`.

---

## 4. Kết quả Implementation Post-Route (Vivado 2025.2 — `impl_2`)

Trích từ [`Vivado/reports/build_rev4_timing.rpt`](../Vivado/reports/build_rev4_timing.rpt), [`build_rev4_utilization.rpt`](../Vivado/reports/build_rev4_utilization.rpt) và [`build_rev4_utilization_hier.rpt`](../Vivado/reports/build_rev4_utilization_hier.rpt):

### 4.1 Timing Summary (`xck26-sfvc784-2LV-c`)

| Miền xung nhịp | Tần số | Endpoints | WNS (Setup) | TNS | WHS (Hold) | THS | Trạng thái |
|---|---|---:|---:|---:|---:|---:|---|
| `clk_pl_0` (`aes_final_ip_0`, AXI Ctrl) | `100.000 MHz` (`10 ns`) | `48,990` | **`+2.348 ns`** | `0.000 ns` | **`+0.012 ns`** | `0.000 ns` | **PASS** |
| `clk_pl_1` (`R_ESRGAN_ACCELERATOR`, HPC0) | `200.000 MHz` (`5 ns`) | `292,811` | **`+0.262 ns`** | `0.000 ns` | **`+0.014 ns`** | `0.000 ns` | **PASS** |
| Tổng hợp toàn SoC | — | `342,065` | **`+0.262 ns`** | `0.000 ns` | **`+0.012 ns`** | `0.000 ns` | **All Timing Met** |

### 4.2 Tài nguyên FPGA phân cấp

| Khối / Thành phần | CLB LUTs | CLB FFs | BRAM Tiles (36/18) | URAM288 | DSP48E2 |
|---|---:|---:|---:|---:|---:|
| **`R_ESRGAN_ACCELERATOR`** (Real-ESRGAN rev 4) | `32,174` | `38,116` | `40` (`32` + `16`) | `48` | `1,088` |
| **`aes_final_ip_0`** (AES-256-GCM rev 1, nguyên bản) | `12,358` | `7,843` | `0` | `0` | `0` |
| **`axi_smc`** (Dual-Clock SmartConnect) | `6,898` | `10,772` | `0` | `0` | `0` |
| **Tổng toàn SoC (`realesrgan_aes_soc_wrapper`)** | **`51,455`** (`43.93%`) | **`56,808`** (`24.25%`) | **`40`** (`27.78%`) | **`48`** (`75.00%`) | **`1,088`** (`87.18%`) |
| *Trữ lượng chip xck26 (KV260)* | *117,120* | *234,240* | *144* | *64* | *1,248* |
