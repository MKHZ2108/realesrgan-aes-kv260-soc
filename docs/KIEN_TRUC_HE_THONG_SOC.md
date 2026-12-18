# Kiến trúc Hệ thống SoC Dual-Clock (Real-ESRGAN x2plus INT8 + AES-256-GCM)

> Ngôn ngữ: [English](SOC_ARCHITECTURE.en.md) | **Tiếng Việt**

Cấu trúc phần cứng và phân vùng bộ nhớ của hệ thống `realesrgan_aes_soc` trên chip **AMD Zynq UltraScale+ MPSoC (`xck26-sfvc784-2LV-c`, Kria KV260)**.

## 1. Sơ đồ khối Dual-Clock

`axi_smc` (`NUM_CLKS=2`) tách riêng hai miền xung nhịp PL để `R_ESRGAN_ACCELERATOR` chạy ở 200 MHz mà không gây áp lực timing lên `aes_final_ip_0` ở 100 MHz:

```mermaid
flowchart LR
    subgraph PS["ZynqMP PS (ARM Cortex-A53 + Linux)"]
        HPM0["M_AXI_HPM0_FPD<br/>(AXI4 Master Control)"]
        HPC0["S_AXI_HPC0_FPD<br/>(64-bit DMA -> DDR_LOW)"]
        CLK0["pl_clk0: 100 MHz"]
        CLK1["pl_clk1: 200 MHz"]
        IRQ["pl_ps_irq0"]
    end

    SMC["axi_smc (2-Clock SmartConnect)<br/>S00=HPM0, S01=SR_DMA<br/>M00=SR_CSR, M01=AES, M02=HPC0"]

    subgraph PL100["Miền 100 MHz (clk_pl_0)"]
        AES["aes_final_ip_0<br/>0xA001_0000 (64 KB)"]
    end

    subgraph PL200["Miền 200 MHz (clk_pl_1)"]
        SR["R_ESRGAN_ACCELERATOR (rev 4)<br/>0xA000_0000 (4 KB)<br/>1,088 DSP48E2 | 48 URAM | 40 BRAM"]
    end

    HPM0 --> SMC
    SMC --> SR
    SMC --> AES
    SR -->|64-bit DMA| SMC
    SMC --> HPC0
    SR -->|sr_irq| IRQ
```

## 2. Bản đồ AXI & Phân vùng DDR

Theo `realesrgan_aes_soc.bd`:

| Master | Slave / Target | Offset | Range | Ghi chú |
|---|---|---:|---:|---|
| `zynq_ultra_ps_e_0/Data` | `R_ESRGAN_ACCELERATOR/S_AXI` | `0xA000_0000` | `4 KB` | CSR `0x00..0x3C` (`clk_pl_1` 200 MHz) |
| `zynq_ultra_ps_e_0/Data` | `aes_final_ip_0/s00_axi` | `0xA001_0000` | `64 KB` | Thanh ghi AES-256-GCM (`clk_pl_0` 100 MHz) |
| `R_ESRGAN_ACCELERATOR/M_AXI` | `zynq_ultra_ps_e_0/SAXIGP0/HPC0_DDR_LOW` | `0x0000_0000` | `2 GB` | DMA đọc/ghi model, workspace, ảnh trong `DDR_LOW` |

Cơ chế Sparse Connectivity chặn `R_ESRGAN_ACCELERATOR/M_AXI` truy cập vào vùng CSR, thanh ghi AES, `DDR_HIGH`, `OCM` hoặc `QSPI`. Mọi địa chỉ DMA vượt `0x8000_0000` cũng bị RTL từ chối (`ERROR_CODE = 1`).

Trong [`system-user.dtsi`](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi), vùng `reserved-memory` 64 MB liên tục (`esrgan_dma_pool@6c000000`, `0x6C00_0000..0x6FFF_FFFF`, `no-map`) được [`hw_driver.py`](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py) ánh xạ qua `/dev/mem` (`O_SYNC`, xóa trắng căn lề 4 KB sau khi suy luận) cho `x2plus_v4.bin`, workspace và buffer ảnh vào/ra.

## 3. Luồng xử lý 4 chặng

Cài đặt trong [`hw_driver.py`](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py) và [`kv260_demo.py`](../kv260_sd_deploy/sd_card_root/demo/kv260_demo.py):

1. **Chặng 1 (`aes_final_ip_0 @ 0xA001_0000`)**: PS mã hóa ảnh `.png` đầu vào với Nonce ngẫu nhiên; phần cứng AES giải mã và so khớp 128-bit GMAC Tag từng byte (sai 1 bit sẽ chặn Chặng 2).
2. **Chặng 2 (`R_ESRGAN_ACCELERATOR @ 0xA000_0000`)**: Chạy 352 lớp Conv + 279 LeakyReLU + 93 Residual Add (23 khối RRDB, INT8 bit-exact), ghi ảnh RGB888 2x rồi xóa trắng buffer rõ trong DDR (4 KB aligned).
3. **Chặng 3 (`aes_final_ip_0 @ 0xA001_0000`)**: Phần cứng AES mã hóa lại ảnh 2x kèm Tag mới thành `*_sr2x.kvec` và `*_aes_encrypted.png`.
4. **Chặng 4 (`aes_gcm_ref.py`)**: PS giải mã `*_sr2x.kvec` ra `*_sr2x_decrypted.png` và ghi log đo đạc vào `demo/output/bao_cao_so_lieu.txt`.

## 4. Kết quả Post-Route (Vivado 2025.2, `impl_2`)

Trích từ [`build_rev4_timing.rpt`](../Vivado/reports/build_rev4_timing.rpt), [`build_rev4_utilization.rpt`](../Vivado/reports/build_rev4_utilization.rpt) và [`build_rev4_utilization_hier.rpt`](../Vivado/reports/build_rev4_utilization_hier.rpt):

| Miền xung | Tần số | Endpoints | WNS | TNS | WHS | THS | Trạng thái |
|---|---:|---:|---:|---:|---:|---:|---|
| `clk_pl_0` (`aes_final_ip_0`, AXI Ctrl) | `100.000 MHz` | `48,990` | `+2.348 ns` | `0.000 ns` | `+0.012 ns` | `0.000 ns` | PASS |
| `clk_pl_1` (`R_ESRGAN_ACCELERATOR`, HPC0) | `200.000 MHz` | `292,811` | `+0.262 ns` | `0.000 ns` | `+0.014 ns` | `0.000 ns` | PASS |

| Khối / Thành phần | CLB LUTs | CLB FFs | BRAM (36/18) | URAM288 | DSP48E2 |
|---|---:|---:|---:|---:|---:|
| `R_ESRGAN_ACCELERATOR` (rev 4) | `32,174` | `38,116` | `40` (`32+16`) | `48` | `1,088` |
| `aes_final_ip_0` (rev 1) | `12,358` | `7,843` | `0` | `0` | `0` |
| `axi_smc` | `6,898` | `10,772` | `0` | `0` | `0` |
| **Tổng toàn SoC (`realesrgan_aes_soc_wrapper`)** | **`51,455` (`43.93%`)** | **`56,808` (`24.25%`)** | **`40` (`27.78%`)** | **`48` (`75.00%`)** | **`1,088` (`87.18%`)** |
| *Trữ lượng chip `xck26`* | *117,120* | *234,240* | *144* | *64* | *1,248* |
