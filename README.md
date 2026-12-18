# Real-ESRGAN x2plus INT8 + AES-256-GCM SoC on Kria KV260

> Language: **English** | [Tiếng Việt](README.vi.md)

Hardware accelerator for 2x Real-ESRGAN x2plus INT8 super-resolution (200 MHz) paired with an AES-256-GCM hardware engine (100 MHz) on AMD Kria KV260 (`xck26-sfvc784-2LV-c`), built with Vivado 2025.2 and PetaLinux 2025.2.

This repository packages the clean **v1 (ABI v4)** design so you can inspect or modify the Vivado project, simulate the RTL in XSim, run the Python demo on a PC without hardware, or flash a microSD card for KV260.

## Architecture

```mermaid
flowchart LR
    PS["ZynqMP PS<br/>M_AXI_HPM0_FPD / S_AXI_HPC0_FPD"] <-->|"AXI4 / AXI4-Lite"| SMC["axi_smc<br/>Dual-Clock SmartConnect"]
    SMC -->|"100 MHz (clk_pl_0)<br/>0xA001_0000 (64K)"| AES["aes_final_ip_0<br/>AES-256-GCM + GMAC Tag"]
    SMC <-->|"200 MHz (clk_pl_1)<br/>0xA000_0000 (4K) + 64-bit DMA"| SR["R_ESRGAN_ACCELERATOR<br/>Real-ESRGAN x2plus INT8 (rev 4)"]
    SR -->|pl_ps_irq0| PS
```

On the board, each test runs through a 4-stage loop from a plain `.png` input:
1. **Stage 1**: PS encrypts the PNG in software with a random nonce; `aes_final_ip_0` (100 MHz) decrypts it and checks the 128-bit GMAC tag (1-bit mismatch stops execution).
2. **Stage 2**: `R_ESRGAN_ACCELERATOR` (200 MHz) runs all 23 RRDB blocks (352 Conv layers, 1,088 DSP48E2, 40 URAM288 workspace `1,310,720 B` + 8 URAM288 activation), writes the 2x RGB888 output, then wipes the plaintext DDR buffers (4 KB aligned).
3. **Stage 3**: `aes_final_ip_0` encrypts the upscaled image into `*_sr2x.kvec` and `*_aes_encrypted.png`.
4. **Stage 4**: PS decrypts and verifies `*_sr2x.kvec` back to `*_sr2x_decrypted.png` + `*_compare.png`, appending timings and quality metrics to `demo/output/bao_cao_so_lieu.txt`.

## Post-Route Results (Vivado 2025.2, `impl_2`)

| Metric | Value | Breakdown |
|---|---:|---|
| `clk_pl_0` (100 MHz) | `WNS = +2.348 ns` | 0 failing out of 48,990 endpoints (`WHS = +0.012 ns`) |
| `clk_pl_1` (200 MHz) | `WNS = +0.262 ns` | 0 failing out of 292,811 endpoints (`WHS = +0.014 ns`) |
| CLB LUTs | `51,455 / 117,120` (`43.93%`) | `R_ESRGAN`: 32,174 / `AES`: 12,358 / `axi_smc`: 6,898 |
| CLB Flip-Flops | `56,808 / 234,240` (`24.25%`) | 0 latches (`R_ESRGAN`: 38,116 / `AES`: 7,843) |
| Block RAM | `40 / 144` (`27.78%`) | 32 RAMB36 + 16 RAMB18 |
| UltraRAM | `48 / 64` (`75.00%`) | 8 activation + 40 workspace (`1,310,720 B`) |
| DSP48E2 | `1,088 / 1,248` (`87.18%`) | 1,024 MACs + 64 requant/LeakyReLU |

## Measured on Kria KV260 ([`benchmarks/kv260_sd_card_results/`](benchmarks/kv260_sd_card_results/))

Logs, CSV metrics, `.kvec` packets, and 36 output PNGs captured directly from the KV260 microSD card:

| Check / Benchmark | Measured Result (`impl_2` v1 ABI v4) | Notes |
|---|---|---|
| Bit-Exact Self-Test (`112x76 -> 224x152`) | `PASS` (`Diff = 0 / 102,144 B`) | FPGA `5,150.69 ms`, 351/351 layers, NIST TC16 pass |
| 9 End-to-End Images (up to `1280x720`) | `PASS` (all 9 images, 1-6 tiles) | 0 B decrypt diff, 1-bit tamper rejected, DDR wiped |
| AES-256-GCM Speedup | `12.52x - 12.78x` | `aes_final_ip_0` vs Cortex-A53 SW AES (`7.9999 b/B` entropy) |
| Sharpness (`Laplacian` vs Bicubic 2x) | `+51.7%` to `+4520.9%` | [`bao_cao_so_lieu.txt`](benchmarks/kv260_sd_card_results/bao_cao_so_lieu.txt), [`summary_metrics.csv`](benchmarks/kv260_sd_card_results/summary_metrics.csv) |

## Quickstart

### 1. Run PC Simulation (Standard Python 3, No Hardware Needed)

```powershell
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim
# Or jump straight to a mode:
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode image --source 1
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode sweep --tiles 64x64,112x76,256x256
```

### 2. Boot on AMD Kria KV260

Copy everything inside [`kv260_sd_deploy/sd_card_root/`](kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`) plus `image.ub` from [Release `v1.0.0`](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) to the root of a FAT32 microSD card. Connect UART (`115200` 8N1) and run:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

### 3. Open in Vivado 2025.2 & Run XSim

On Windows, clone into a short path (`< 70` chars, e.g. `D:\kv260_soc`) to avoid Vivado's 260-char path limit. Install `kv260_som:part0:1.4` from Vivado Store if missing.

```powershell
vivado Vivado/project/project.xpr
# Or rebuild project cleanly from Tcl:
vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl
# After editing RTL in Vivado/ip_repo_realesrgan_aes/realesrgan/src/:
vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl
# Run XSim RTL verification:
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
```

## Repository Layout

- `Vivado/` - Vivado 2025.2 project (`project/project.xpr`, Block Design, `.bit`, `impl_2/*.rpt`), packaged IP repo, `.xsa`/`.hwh`, and Tcl build scripts
- `ip/realesrgan_x2plus/` - Clean 11-file RTL, XSim testbench, weight packer (`pack_x2plus_hw.py`), PYNQ runner, and `reference/`
- `handover/` - C register headers (`realesrgan_regs.h` @ `0xA000_0000`, `aes_gcm_regs.h` @ `0xA001_0000`)
- `models/fp32/` & `simulation/int8-reference/` - FP32 RRDBNet source and PyTorch FX INT8 quantization reference
- `kv260_sd_deploy/` - Boot files, PetaLinux `system-user.dtsi`/build script, and on-board demo/benchmark suite
- `benchmarks/kv260_sd_card_results/` - Captured KV260 hardware logs, CSV metrics, `.kvec`, and comparison PNGs
- `docs/` - Guides, architecture notes, RTL/SoC audits, diagrams (`so-do-luong-du-lieu/`), and browser visualizer ([`mo-phong-luong-du-lieu/index.html`](docs/mo-phong-luong-du-lieu/index.html))

## Documentation

- [Operation & Development Guide](docs/GUIDE.md)
- [SoC Handover Notes](docs/SOC_HANDOVER.en.md)
- [SoC Dual-Clock Architecture](docs/SOC_ARCHITECTURE.en.md)
- [Real-ESRGAN IP ABI v4](ip/realesrgan_x2plus/ABI.en.md)
- [KV260 Hardware Benchmark Results](benchmarks/kv260_sd_card_results/README.md)
- [On-Board Demo Run Guide](kv260_sd_deploy/sd_card_root/demo/RUN_GUIDE.en.md)
