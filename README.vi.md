# Real-ESRGAN x2plus INT8 + AES-256-GCM SoC trên Kria KV260

> Ngôn ngữ: [English](README.md) | **Tiếng Việt**

Hệ thống tăng tốc siêu phân giải ảnh 2x Real-ESRGAN x2plus INT8 (200 MHz) kết hợp khối mã hóa phần cứng AES-256-GCM (100 MHz) trên AMD Kria KV260 (`xck26-sfvc784-2LV-c`), xây dựng bằng Vivado 2025.2 và PetaLinux 2025.2.

Repo chứa bản **v1 (ABI v4)** đã chạy ổn định để bạn mở trực tiếp project Vivado, mô phỏng RTL trên XSim, chạy demo bằng Python ngay trên PC, hoặc chép thẻ nhớ chạy thật trên board KV260.

## Kiến trúc tổng quan

```mermaid
flowchart LR
    PS["ZynqMP PS<br/>M_AXI_HPM0_FPD / S_AXI_HPC0_FPD"] <-->|"AXI4 / AXI4-Lite"| SMC["axi_smc<br/>Dual-Clock SmartConnect"]
    SMC -->|"100 MHz (clk_pl_0)<br/>0xA001_0000 (64K)"| AES["aes_final_ip_0<br/>AES-256-GCM + GMAC Tag"]
    SMC <-->|"200 MHz (clk_pl_1)<br/>0xA000_0000 (4K) + 64-bit DMA"| SR["R_ESRGAN_ACCELERATOR<br/>Real-ESRGAN x2plus INT8 (rev 4)"]
    SR -->|pl_ps_irq0| PS
```

Trên board, mỗi ảnh `.png` đầu vào đi qua chu trình 4 chặng:
1. **Chặng 1**: PS mã hóa PNG bằng phần mềm với Nonce ngẫu nhiên; `aes_final_ip_0` (100 MHz) giải mã và kiểm tra GMAC Tag 128-bit (sai 1 bit sẽ chặn bước tiếp theo).
2. **Chặng 2**: `R_ESRGAN_ACCELERATOR` (200 MHz) chạy 23 khối RRDB (352 lớp Conv, 1,088 DSP48E2, 40 URAM288 workspace `1,310,720 B` + 8 URAM288 activation), ghi ảnh RGB888 2x rồi xóa trắng vùng đệm rõ trong DDR (căn lề 4 KB).
3. **Chặng 3**: `aes_final_ip_0` mã hóa lại ảnh 2x thành `*_sr2x.kvec` và ảnh nhiễu `*_aes_encrypted.png`.
4. **Chặng 4**: PS giải mã và xác thực `*_sr2x.kvec` ra `*_sr2x_decrypted.png` + `*_compare.png`, ghi số liệu vào `demo/output/bao_cao_so_lieu.txt`.

## Kết quả Post-Route (Vivado 2025.2, `impl_2`)

| Chỉ tiêu | Giá trị | Chi tiết |
|---|---:|---|
| `clk_pl_0` (100 MHz) | `WNS = +2.348 ns` | 0 lỗi trên 48,990 endpoints (`WHS = +0.012 ns`) |
| `clk_pl_1` (200 MHz) | `WNS = +0.262 ns` | 0 lỗi trên 292,811 endpoints (`WHS = +0.014 ns`) |
| CLB LUTs | `51,455 / 117,120` (`43.93%`) | `R_ESRGAN`: 32,174 / `AES`: 12,358 / `axi_smc`: 6,898 |
| CLB Flip-Flops | `56,808 / 234,240` (`24.25%`) | 0 latch (`R_ESRGAN`: 38,116 / `AES`: 7,843) |
| Block RAM | `40 / 144` (`27.78%`) | 32 RAMB36 + 16 RAMB18 |
| UltraRAM | `48 / 64` (`75.00%`) | 8 activation + 40 workspace (`1,310,720 B`) |
| DSP48E2 | `1,088 / 1,248` (`87.18%`) | 1,024 MAC + 64 requant/LeakyReLU |

## Số liệu đo thực tế trên KV260 ([`benchmarks/kv260_sd_card_results/`](benchmarks/kv260_sd_card_results/))

Nhật ký, bảng CSV, các file `.kvec` và 36 ảnh kết quả lấy trực tiếp từ thẻ microSD sau khi chạy trên KV260:

| Hạng mục | Kết quả đo (`impl_2` v1 ABI v4) | Ghi chú |
|---|---|---|
| Tự kiểm tra Bit-Exact (`112x76 -> 224x152`) | `PASS` (`Diff = 0 / 102,144 B`) | FPGA `5,150.69 ms`, 351/351 lớp, NIST TC16 đạt |
| Chạy 4 chặng trên 9 ảnh (tới `1280x720`) | `PASS` (9/9 ảnh, 1-6 tiles) | 0 B sai khác giải mã, chặn sửa 1-bit, xóa trắng DDR |
| Tăng tốc phần cứng AES-256-GCM | `12.52x - 12.78x` | `aes_final_ip_0` so với SW ARM Cortex-A53 (entropy `7.9999 b/B`) |
| Độ nét (`Laplacian` so với Bicubic 2x) | `+51.7%` đến `+4520.9%` | [`bao_cao_so_lieu.txt`](benchmarks/kv260_sd_card_results/bao_cao_so_lieu.txt), [`summary_metrics.csv`](benchmarks/kv260_sd_card_results/summary_metrics.csv) |

## Chạy nhanh

### 1. Mô phỏng trên PC (Python 3 chuẩn, không cần kit)

```powershell
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim
# Hoặc gọi thẳng từng chế độ:
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode image --source 1
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode sweep --tiles 64x64,112x76,256x256
```

### 2. Chạy trên board AMD Kria KV260

Chép toàn bộ thư mục [`kv260_sd_deploy/sd_card_root/`](kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`) cùng file `image.ub` trong [Release `v1.0.0`](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) vào thư mục gốc thẻ microSD FAT32. Mở UART (`115200` 8N1) rồi gõ:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

### 3. Mở Vivado 2025.2 & chạy XSim

Trên Windows, nên clone vào đường dẫn ngắn (`< 70` ký tự, ví dụ `D:\kv260_soc`) để tránh lỗi giới hạn 260 ký tự của Vivado. Nếu thiếu board file KV260, cài `kv260_som:part0:1.4` trong Vivado Store.

```powershell
vivado Vivado/project/project.xpr
# Hoặc tạo lại project sạch từ Tcl:
vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl
# Sau khi sửa RTL ở Vivado/ip_repo_realesrgan_aes/realesrgan/src/:
vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl
# Mô phỏng RTL bằng XSim:
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
```

## Cấu trúc thư mục

- `Vivado/` - Project Vivado 2025.2 (`project/project.xpr`, Block Design, `.bit`, `impl_2/*.rpt`), IP repo, `.xsa`/`.hwh` và script Tcl
- `ip/realesrgan_x2plus/` - 11 file RTL sạch, testbench XSim, tool đóng gói `pack_x2plus_hw.py`, runner PYNQ và `reference/`
- `handover/` - Header C (`realesrgan_regs.h` @ `0xA000_0000`, `aes_gcm_regs.h` @ `0xA001_0000`)
- `models/fp32/` & `simulation/int8-reference/` - Mạng RRDBNet FP32 và script lượng tử hóa INT8 PyTorch FX
- `kv260_sd_deploy/` - File boot thẻ SD, cấu hình PetaLinux `system-user.dtsi`, bộ demo & benchmark trên board
- `benchmarks/kv260_sd_card_results/` - Log chạy thực tế trên KV260, bảng CSV, file `.kvec` và ảnh so sánh
- `docs/` - Tài liệu hướng dẫn, kiến trúc, báo cáo audit, sơ đồ (`so-do-luong-du-lieu/`) và mô phỏng web ([`mo-phong-luong-du-lieu/index.html`](docs/mo-phong-luong-du-lieu/index.html))

## Tài liệu chi tiết

- [Hướng dẫn vận hành & phát triển](docs/HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md)
- [Tài liệu bàn giao SoC](docs/SOC_HANDOVER.md)
- [Kiến trúc hệ thống SoC Dual-Clock](docs/KIEN_TRUC_HE_THONG_SOC.md)
- [Đặc tả Real-ESRGAN IP ABI v4](ip/realesrgan_x2plus/ABI.md)
- [Kết quả đo đạc thực tế trên KV260](benchmarks/kv260_sd_card_results/README.vi.md)
- [Hướng dẫn chạy demo trên thẻ nhớ KV260](kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md)
