# Kết quả Đo đạc Thực tế trên Kria KV260 (Từ Thẻ microSD)

> Ngôn ngữ: [English](README.md) | **Tiếng Việt**

Nhật ký gốc, bảng CSV, các gói `.kvec` và ảnh đầu ra thu được khi chạy trực tiếp trên kit **AMD Kria KV260 (`xck26-sfvc784-2LV-c`)** boot từ thẻ nhớ microSD.

## Cấu hình phần cứng khi đo

- **Bitstream (`system.bit`)**: `7,797,838 B`, SHA-256 `e8cfd0f6dbff3a12...` — trùng khớp [`realesrgan_aes_soc_wrapper.bit`](../../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit) (IP v1 rev 4, ABI v4).
- **Xung nhịp PL đo trên Linux**: `pl0 = 90.91 MHz` (`aes_final_ip_0`), `pl1 = 166.67 MHz` (`R_ESRGAN_ACCELERATOR`).
- **Trọng số (`x2plus_v4.bin`)**: `16,821,328 B`, nạp DDR mất `45.40 - 46.90 ms`.
- **Dấu thời gian**: Mốc `2025-05-29` trong [`bao_cao_so_lieu.txt`](bao_cao_so_lieu.txt) là giờ mặc định khi PetaLinux boot offline không có NTP/pin RTC.

## 1. Tự kiểm tra Bit-Exact (`SELFTEST`)

- `vector_01_input.png` (`112x76 -> 224x152`): `5,150.69 ms`, `351/351` lớp, khớp `102,144/102,144 B` (`Diff = 0`, `MaxErr = 0`).
- AES-256-GCM phần cứng (`0xA001_0000`, vector NIST TC16): `Enc = True`, `Dec = True`, `TamperReject = True` (`Tag: 2df7cd675b4f09163b41ebf980a7f638`).

## 2. Kết quả chạy 9 ảnh trên Board (1-6 Tiles, tới `1280x720`)

Tổng hợp từ [`bao_cao_so_lieu.txt`](bao_cao_so_lieu.txt) và [`summary_metrics.csv`](summary_metrics.csv) (ảnh `06_face.png` chạy 2 lần để kiểm tra độ ổn định, thời gian FPGA chỉ lệch `1.97 ms`):

| # | Ảnh đầu vào | Kích thước (`In -> Out`) | Tiles | FPGA (`ms`) | AES HW (`ms`) | AES SW (`ms`) | Tăng tốc AES | Laplacian | Tenengrad | PSNR / SSIM | Kiểm tra bảo mật |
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

Ghi chú:
- Ở kích thước `112x76`, dữ liệu trung gian nằm gọn trong `1,310,720 B` (40 URAM288) trên chip nên chạy mất `5.15 s`. Với các tile lớn tới `256x256`, phần vượt dung lượng URAM tràn sang DDR (`~164.5 s/tile`).
- `aes_final_ip_0` nhanh hơn AES-GCM phần mềm trên ARM Cortex-A53 từ `12.52x - 12.78x` (`45` chu kỳ/block 64B, entropy bản mã `7.9997 - 7.9999 b/B`, chặn 100% gói bị sửa 1-bit).

## 3. Ảnh kết quả mẫu ([`output/`](output/))

Toàn bộ 36 file đầu ra cho 9 ảnh (`*_sr2x_decrypted.png`, `*_compare.png`, `*_aes_encrypted.png`, `*_sr2x.kvec`) nằm trong [`output/`](output/).

![So sánh 01_plate](output/01_plate_compare.png)

![So sánh 06_face](output/06_face_compare.png)

![So sánh anh_chim_mo_4tiles](output/anh_chim_mo_4tiles_compare.png)

## 4. Tự giải mã kiểm tra file `.kvec` trên PC

```powershell
python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec verify_01_plate.png
python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt --wrong-key benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec
```
