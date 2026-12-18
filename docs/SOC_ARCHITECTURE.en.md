# Dual-Clock SoC Architecture (Real-ESRGAN x2plus INT8 + AES-256-GCM)

> Language: **English** | [Tiếng Việt](KIEN_TRUC_HE_THONG_SOC.md)

Hardware and memory layout of the `realesrgan_aes_soc` design on **AMD Zynq UltraScale+ MPSoC (`xck26-sfvc784-2LV-c`, Kria KV260)**.

## 1. Dual-Clock Block Diagram

`axi_smc` (`NUM_CLKS=2`) isolates two PL clock domains so `R_ESRGAN_ACCELERATOR` runs at 200 MHz without stressing `aes_final_ip_0` at 100 MHz:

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

    subgraph PL100["100 MHz Domain (clk_pl_0)"]
        AES["aes_final_ip_0<br/>0xA001_0000 (64 KB)"]
    end

    subgraph PL200["200 MHz Domain (clk_pl_1)"]
        SR["R_ESRGAN_ACCELERATOR (rev 4)<br/>0xA000_0000 (4 KB)<br/>1,088 DSP48E2 | 48 URAM | 40 BRAM"]
    end

    HPM0 --> SMC
    SMC --> SR
    SMC --> AES
    SR -->|64-bit DMA| SMC
    SMC --> HPC0
    SR -->|sr_irq| IRQ
```

## 2. AXI Address Map & DDR Memory Pool

From `realesrgan_aes_soc.bd`:

| Master | Slave / Target | Offset | Range | Notes |
|---|---|---:|---:|---|
| `zynq_ultra_ps_e_0/Data` | `R_ESRGAN_ACCELERATOR/S_AXI` | `0xA000_0000` | `4 KB` | CSR `0x00..0x3C` (`clk_pl_1` 200 MHz) |
| `zynq_ultra_ps_e_0/Data` | `aes_final_ip_0/s00_axi` | `0xA001_0000` | `64 KB` | AES-256-GCM CSRs (`clk_pl_0` 100 MHz) |
| `R_ESRGAN_ACCELERATOR/M_AXI` | `zynq_ultra_ps_e_0/SAXIGP0/HPC0_DDR_LOW` | `0x0000_0000` | `2 GB` | DMA weights/images/workspace in `DDR_LOW` |

Sparse connectivity blocks `R_ESRGAN_ACCELERATOR/M_AXI` from accessing CSR space, AES registers, `DDR_HIGH`, `OCM`, or `QSPI`. Any out-of-range DMA address (`>= 0x8000_0000`) is also rejected inside the RTL (`ERROR_CODE = 1`).

In [`system-user.dtsi`](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi), a contiguous 64 MB `reserved-memory` region (`esrgan_dma_pool@6c000000`, `0x6C00_0000..0x6FFF_FFFF`, `no-map`) is mapped by [`hw_driver.py`](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py) via `/dev/mem` (`O_SYNC`, 4 KB-aligned zeroize after inference) for weights (`x2plus_v4.bin`), workspace, input, and output buffers.

## 3. 4-Stage Pipeline Flow

Implemented in [`hw_driver.py`](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py) and [`kv260_demo.py`](../kv260_sd_deploy/sd_card_root/demo/kv260_demo.py):

1. **Stage 1 (`aes_final_ip_0 @ 0xA001_0000`)**: PS encrypts the `.png` input in software with a random nonce; hardware AES decrypts and checks the 128-bit GMAC tag byte-by-byte (any 1-bit tamper or wrong key blocks Stage 2).
2. **Stage 2 (`R_ESRGAN_ACCELERATOR @ 0xA000_0000`)**: Runs all 352 Conv layers + 279 LeakyReLU + 93 Residual Add operations (23 RRDB blocks, bit-exact INT8), writes 2x RGB888 output, then wipes plaintext DDR buffers (4 KB aligned).
3. **Stage 3 (`aes_final_ip_0 @ 0xA001_0000`)**: Hardware AES re-encrypts the 2x result with fresh tags into `*_sr2x.kvec` and `*_aes_encrypted.png`.
4. **Stage 4 (`aes_gcm_ref.py`)**: PS decrypts `*_sr2x.kvec` into `*_sr2x_decrypted.png` and logs metrics to `demo/output/bao_cao_so_lieu.txt`.

## 4. Post-Route Summary (Vivado 2025.2, `impl_2`)

Extracted from [`build_rev4_timing.rpt`](../Vivado/reports/build_rev4_timing.rpt), [`build_rev4_utilization.rpt`](../Vivado/reports/build_rev4_utilization.rpt), and [`build_rev4_utilization_hier.rpt`](../Vivado/reports/build_rev4_utilization_hier.rpt):

| Clock Domain | Frequency | Endpoints | WNS | TNS | WHS | THS | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| `clk_pl_0` (`aes_final_ip_0`, AXI Ctrl) | `100.000 MHz` | `48,990` | `+2.348 ns` | `0.000 ns` | `+0.012 ns` | `0.000 ns` | PASS |
| `clk_pl_1` (`R_ESRGAN_ACCELERATOR`, HPC0) | `200.000 MHz` | `292,811` | `+0.262 ns` | `0.000 ns` | `+0.014 ns` | `0.000 ns` | PASS |

| Instance / Scope | CLB LUTs | CLB FFs | BRAM (36/18) | URAM288 | DSP48E2 |
|---|---:|---:|---:|---:|---:|
| `R_ESRGAN_ACCELERATOR` (rev 4) | `32,174` | `38,116` | `40` (`32+16`) | `48` | `1,088` |
| `aes_final_ip_0` (rev 1) | `12,358` | `7,843` | `0` | `0` | `0` |
| `axi_smc` | `6,898` | `10,772` | `0` | `0` | `0` |
| **Total SoC (`realesrgan_aes_soc_wrapper`)** | **`51,455` (`43.93%`)** | **`56,808` (`24.25%`)** | **`40` (`27.78%`)** | **`48` (`75.00%`)** | **`1,088` (`87.18%`)** |
| *Device capacity (`xck26`)* | *117,120* | *234,240* | *144* | *64* | *1,248* |
