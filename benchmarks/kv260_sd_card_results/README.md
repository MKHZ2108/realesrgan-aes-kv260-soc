# KV260 Hardware Benchmark Results (From microSD Card)

> Language: **English** | [Tiếng Việt](README.vi.md)

Raw logs, CSV metrics, `.kvec` packets, and PNG outputs captured from physical runs on **AMD Kria KV260 (`xck26-sfvc784-2LV-c`)** booting off the microSD card.

## Verified Hardware Setup

- **Bitstream (`system.bit`)**: `7,797,838 B`, SHA-256 `e8cfd0f6dbff3a12...` — exact match to [`realesrgan_aes_soc_wrapper.bit`](../../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit) (IP v1 rev 4, ABI v4).
- **PL Clocks (reported by Linux)**: `pl0 = 90.91 MHz` (`aes_final_ip_0`), `pl1 = 166.67 MHz` (`R_ESRGAN_ACCELERATOR`).
- **Weights (`x2plus_v4.bin`)**: `16,821,328 B`, DDR load time `45.40 - 46.90 ms`.
- **Timestamps**: `2025-05-29` in [`bao_cao_so_lieu.txt`](bao_cao_so_lieu.txt) reflects KV260 offline PetaLinux boot without NTP/RTC.

## 1. Bit-Exact Self-Test

- `vector_01_input.png` (`112x76 -> 224x152`): `5,150.69 ms`, `351/351` layers, `102,144/102,144 B` matched (`Diff = 0`, `MaxErr = 0`).
- Hardware AES-256-GCM (`0xA001_0000`, NIST TC16): `Enc = True`, `Dec = True`, `TamperReject = True` (`Tag: 2df7cd675b4f09163b41ebf980a7f638`).

## 2. Measured End-to-End Runs (1-6 Tiles, Up to `1280x720`)

Parsed from [`bao_cao_so_lieu.txt`](bao_cao_so_lieu.txt) and [`summary_metrics.csv`](summary_metrics.csv) (`06_face.png` was run twice to check repeatability; FPGA latency varied by `1.97 ms`):

| # | Input Image | Resolution (`In -> Out`) | Tiles | FPGA (`ms`) | AES HW (`ms`) | AES SW (`ms`) | AES Speedup | Laplacian | Tenengrad | PSNR / SSIM | Security Check |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| 1 | `01_plate.png` | `112x76 -> 224x152` | 1 | `5,150.2` | `269.2` | — | — | `+212.2%` | `+40.8%` | — | `OK` / `Zeroize: YES` |
| 2 | `chan_dung.png` | `320x180 -> 640x360` | 2 | `215,697.23` | `1,802.42` | `23,033.61` | `12.78x` | `+399.2%` | `+68.8%` | `29.45 dB / 0.8285` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 3 | `06_face.png` (1) | `320x240 -> 640x480` | 2 | `303,970.78` | `2,432.13` | `30,781.55` | `12.66x` | `+4520.9%` | `+429.9%` | `26.79 dB / 0.8350` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 4 | `06_face.png` (2) | `320x240 -> 640x480` | 2 | `303,968.81` | `2,432.12` | `30,757.21` | `12.65x` | `+4520.9%` | `+429.9%` | `26.79 dB / 0.8350` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 5 | `07_wide.png` | `512x256 -> 1024x512` | 3 | `493,662.25` | `4,154.04` | `51,989.50` | `12.52x` | `+2035.0%` | `+357.7%` | `22.61 dB / 0.7655` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 6 | `14_car2.png` | `480x360 -> 960x720` | 4 | `658,216.68` | `5,472.50` | `68,735.80` | `12.56x` | `+3635.3%` | `+353.4%` | `25.70 dB / 0.8088` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 7 | `anh_chim_mo_4tiles.png` | `496x492 -> 992x984` | 4 | `658,221.51` | `7,638.19` | `97,200.53` | `12.73x` | `+1571.6%` | `+73.2%` | `30.41 dB / 0.8783` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 8 | `anh_chim_net_4tiles.png` | `472x496 -> 944x992` | 4 | `658,221.50` | `7,340.26` | `92,978.99` | `12.67x` | `+1391.4%` | `+24.5%` | `31.75 dB / 0.8834` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 9 | `tau_hoa_4tiles.png` | `496x386 -> 992x772` | 4 | `658,223.62` | `6,044.98` | `75,730.92` | `12.53x` | `+51.7%` | `-50.5%` | `20.75 dB / 0.4229` | `TAG OK` / `Diff=0` / `Tamper REJECT` |
| 10 | `chan_dung_net.png` | `640x360 -> 1280x720` | 6 | `987,329.78` | `7,235.86` | `91,689.57` | `12.67x` | `+509.5%` | `+46.3%` | `31.01 dB / 0.8568` | `TAG OK` / `Diff=0` / `Tamper REJECT` |

Notes:
- At `112x76`, intermediate tensors fit inside the `1,310,720 B` (40 URAM288) on-chip workspace (`5.15 s`). Larger `256x256` tiles spill to the DDR fallback (`~164.5 s/tile`).
- `aes_final_ip_0` runs `12.52x - 12.78x` faster than Cortex-A53 SW AES (45 cycles per 64 B block, ciphertext entropy `7.9997 - 7.9999 b/B`, 100% 1-bit tamper rejection).

## 3. Sample Outputs ([`output/`](output/))

All 36 generated files (`*_sr2x_decrypted.png`, `*_compare.png`, `*_aes_encrypted.png`, `*_sr2x.kvec` across 9 images) are stored in [`output/`](output/).

![01_plate comparison](output/01_plate_compare.png)

![06_face comparison](output/06_face_compare.png)

![anh_chim_mo_4tiles comparison](output/anh_chim_mo_4tiles_compare.png)

## 4. Verify a Hardware `.kvec` on PC

```powershell
python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec verify_01_plate.png
python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt --wrong-key benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec
```
