# Real-ESRGAN x2plus INT8 (200 MHz) + AES-256-GCM (100 MHz) Secure SoC on AMD Kria KV260

Hệ thống tăng tốc siêu phân giải ảnh **Real-ESRGAN x2plus INT8** kết hợp bảo mật **AES-256-GCM** đầu-cuối (4-Stage End-to-End Hardware Security Pipeline) triển khai trên **AMD Kria KV260 (`xck26-sfvc784-2LV-c`)** bằng **Vivado 2025.2** và **PetaLinux 2025.2**.

Repo này chứa **đầy đủ mọi thành phần cần thiết (bản hoàn chỉnh v1 — ABI v4)** để bạn có thể:
1. **Mở trực tiếp Vivado Project (`Vivado/project/project.xpr`)**, xem/chỉnh sửa Block Design `realesrgan_aes_soc`, chỉnh sửa RTL IP, mô phỏng **Vivado XSim**, và tổng hợp/build lại **Bitstream + XSA**.
2. **Chạy Demo & Benchmark ngay trên PC** (`--sim`: Self-Test bit-exact, luồng 4 chặng AES+AI, FPGA Tile Sweep, CPU INT8 benchmark, thuần Python 3 chuẩn — không cần kit KV260).
3. **Nạp thẻ microSD chạy thật trên Kria KV260** (sẵn `BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`, và `image.ub` ở Release `v1.0.0`).

---

## Kiến trúc tổng quan Dual-Clock SoC

```mermaid
flowchart LR
    PS["ZynqMP PS<br/>M_AXI_HPM0_FPD / S_AXI_HPC0_FPD"] <-->|"AXI4 / AXI4-Lite"| SMC["axi_smc<br/>Dual-Clock SmartConnect"]
    SMC -->|"100 MHz (clk_pl_0)<br/>0xA001_0000 (64K)"| AES["aes_final_ip_0<br/>AES-256-GCM + GMAC Tag"]
    SMC <-->|"200 MHz (clk_pl_1)<br/>0xA000_0000 (4K) + 64-bit DMA"| SR["R_ESRGAN_ACCELERATOR<br/>Real-ESRGAN x2plus INT8 (rev 4)"]
    SR -->|pl_ps_irq0| PS
```

- **Luồng bảo mật 4 chặng khép kín ngay trên board (đầu vào chỉ cần ảnh `.png`)**:
  1. **Stage 1 (`Board SW AES-256-GCM Encrypt` → `aes_final_ip_0 @ 100 MHz`)**: Board tự mã hóa ảnh `.png` đầu vào với Nonce ngẫu nhiên, sau đó đẩy sang IP AES phần cứng giải mã & kiểm tra **128-bit GMAC Tag** — sai 1-bit ciphertext hoặc sai key sẽ **chặn Stage 2 ngay lập tức**.
  2. **Stage 2 (`R_ESRGAN_ACCELERATOR @ 200 MHz`)**: Chạy tuần tự toàn bộ 23 khối RRDB (`352` lớp Conv 3×3 INT8, `1.088` DSP48E2, `40` URAM288 workspace `1.310.720 B` + `8` URAM288 activation), phóng đại RGB888 ×2 bit-exact (`0/102.144` byte sai khác), sau đó **xóa trắng (zeroize 4 KB-aligned)** buffer bản rõ trong DDR.
  3. **Stage 3 (`aes_final_ip_0 @ 100 MHz`)**: IP AES phần cứng mã hóa lại ảnh ×2 kèm GMAC Tag thành `*_sr2x.kvec` + ảnh nhiễu `*_aes_encrypted.png`.
  4. **Stage 4 (`Board SW AES-256-GCM Decrypt`)**: Giải mã `*_sr2x.kvec` trực tiếp thành ảnh rõ nét `*_sr2x_decrypted.png` + `*_compare.png`, tự động ghi log đo đạc vào `demo/output/bao_cao_so_lieu.txt`.

---

## Kết quả Implementation Post-Route (Vivado 2025.2 — `impl_2`)

| Chỉ tiêu | Kết quả đạt được | Chi tiết |
|---|---:|---|
| **Timing `clk_pl_0` (`100 MHz`)** | **`WNS = +2.348 ns`** | `0` lỗi trên `48,990` endpoints (`WHS = +0.012 ns`) |
| **Timing `clk_pl_1` (`200 MHz`)** | **`WNS = +0.262 ns`** | `0` lỗi trên `292,811` endpoints (`WHS = +0.014 ns`) |
| **CLB LUTs** | `51,455 / 117,120` (**`43.93%`**) | `R_ESRGAN`: `32,174` · `AES`: `12,358` · `axi_smc`: `6,898` |
| **CLB Flip-Flops** | `56,808 / 234,240` (**`24.25%`**) | `0` Latch · `R_ESRGAN`: `38,116` · `AES`: `7,843` |
| **Block RAM Tiles** | `40 / 144` (**`27.78%`**) | `32 RAMB36 + 16 RAMB18` (Weight & Output tiles) |
| **UltraRAM (`URAM288`)** | `48 / 64` (**`75.00%`**) | `8` Activation URAM + `40` Local Workspace (`1,310,720 B`) |
| **DSP48E2** | `1,088 / 1,248` (**`87.18%`**) | `1,024` MAC Array + `64` Requant/LeakyReLU |

### Kết quả đo đạc thực tế trên Board AMD Kria KV260 (Từ thẻ microSD)

Toàn bộ nhật ký, bảng số liệu CSV và **36 file kết quả đầu ra** (ảnh sau giải mã, ảnh so sánh 3 khung, ảnh nhiễu AES và gói mã hóa `.kvec`) chạy trực tiếp trên kit KV260 đã được lưu tại [**`benchmarks/kv260_sd_card_results/`**](benchmarks/kv260_sd_card_results/):

| Hạng mục kiểm chứng trên KV260 | Kết quả đo thực tế (`impl_2` v1 ABI v4) | Chi tiết |
|---|---|---|
| **Bit-Exact Self-Test (`112×76 -> 224×152`)** | **`PASS` (`Diff = 0 / 102,144 B`)** | FPGA `5,150.69 ms` · `351/351` layers · NIST TC16 `Enc/Dec/Tamper = PASS` |
| **Chạy khép kín 4 chặng trên `9` ảnh** | **`100% PASS` (tới HD `1280×720`)** | `0 B` sai khác · từ chối 100% giả mạo `1-bit` · tự động xóa trắng DDR (`YES`) |
| **Tăng tốc phần cứng AES-256-GCM** | **`12.52× – 12.78×`** | `aes_final_ip_0` vs AES-GCM phần mềm trên ARM Cortex-A53 (`7.9999 b/B` entropy) |
| **Cải thiện độ nét (`Laplacian` vs Bicubic 2×)** | **`+51.7%` đến `+4520.9%`** | [`bao_cao_so_lieu.txt`](benchmarks/kv260_sd_card_results/bao_cao_so_lieu.txt) · [`summary_metrics.csv`](benchmarks/kv260_sd_card_results/summary_metrics.csv) |

---

## Bắt đầu nhanh (Quickstart)

### 1. Chạy thử Demo & Benchmark trên PC (`--sim`, Python 3 chuẩn)

```powershell
# Mở Menu tương tác [0-6] trên Terminal (Self-Test, 4-Stage Pipeline, Tile Sweep, CPU Speedup, Decrypt)
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim

# Hoặc chạy trực tiếp từng chế độ:
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode image --source 1
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode sweep --tiles 64x64,112x76,256x256
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode cpu --cpu-tiles 112x76 --cpu-rrdb 1
```

### 2. Chạy trên Board AMD Kria KV260 (Thẻ microSD FAT32)

Copy các mục trong [`kv260_sd_deploy/sd_card_root/`](kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`) và tải thêm `image.ub` (hoặc giải nén toàn bộ `kv260_sd_boot_v1.0.0.zip`) từ [**GitHub Releases (`v1.0.0`)**](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) vào thư mục gốc thẻ microSD FAT32, cắm vào KV260, mở PuTTY (`115200` 8N1) và chạy:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

> Chọn trực tiếp `[1]..[6]` ngay trên PuTTY (hoặc truyền cờ `--mode image --source 1`, `--mode sweep`, `--mode cpu`, `--mode decrypt`).

### 3. Mở Vivado Project, Xem Sơ đồ khối & Build Bitstream (Vivado 2025.2)

> **Lưu ý trên Windows**: Do giới hạn đường dẫn 260 ký tự của Vivado trên Windows, hãy clone repo vào đường dẫn ngắn (ví dụ `D:\realesrgan-aes-kv260-soc` hoặc `C:\src\realesrgan-aes-kv260-soc`) trước khi mở Vivado. Nếu Vivado báo chưa có board file `kv260_som:part0:1.4`, cài qua `Tools -> Vivado Store -> Boards`.

```powershell
# Cách 1: Mở thẳng Vivado Project đã cấu hình sẵn (kèm BD, wrapper, impl_2 .bit & báo cáo)
vivado Vivado/project/project.xpr

# Cách 2: Hoặc tái tạo sạch project + Block Design từ đầu bằng Tcl (0 phụ thuộc ngoài)
vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl

# Cách 3: Nâng cấp IP Real-ESRGAN (sau khi sửa RTL) + tổng hợp + route + xuất Bitstream/XSA/Reports
vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl
```

### 4. Mô phỏng kiểm chứng RTL bằng Vivado XSim

```powershell
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
```

---

## Cấu trúc thư mục

```text
realesrgan-aes-kv260-soc/
├── README.md                                  # Tổng quan dự án & hướng dẫn chạy nhanh
├── constraints/kv260.xdc                      # Ràng buộc bảo vệ quá nhiệt OVERTEMPSHUTDOWN
├── handover/
│   ├── realesrgan_regs.h                      # C header thanh ghi IP Real-ESRGAN (0xA000_0000, v1 ABI v4)
│   └── aes_gcm_regs.h                         # C header thanh ghi IP AES-256-GCM (0xA001_0000)
├── benchmarks/kv260_sd_card_results/          # Nhật ký, summary_metrics.csv & 36 file kết quả chạy thật trên KV260
├── docs/
│   ├── HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md    # Hướng dẫn chi tiết PC Demo, KV260, Vivado & PetaLinux
│   ├── SOC_HANDOVER.md                        # Tài liệu bàn giao SoC chi tiết cho FPGA / Embedded / AI
│   ├── KIEN_TRUC_HE_THONG_SOC.md              # Chi tiết Dual-Clock SoC, AXI Map, Pipeline & Timing
│   ├── REALESRGAN_AES_SOC_AUDIT.md            # Rà soát tích hợp & giao thức AXI SoC Real-ESRGAN + AES
│   ├── REALESRGAN_X2PLUS_RTL_AUDIT.md         # Rà soát RTL & mô phỏng hồi quy IP Real-ESRGAN rev 4
│   ├── REALESRGAN_X2PLUS_INT8_HANDOFF.md      # Quy ước số học INT8 & benchmark tham chiếu
│   ├── so-do-luong-du-lieu/                   # Sơ đồ khối luồng dữ liệu DDR -> Tile -> Ảnh ×2 (PNG/SVG)
│   └── mo-phong-luong-du-lieu/                # Trình mô phỏng trực quan tương tác (mở index.html)
├── ip/realesrgan_x2plus/
│   ├── ABI.md                                 # Đặc tả thanh ghi CSR, ABI v4 & kiểm chứng XSim
│   ├── rtl/                                   # 11 file RTL sạch của IP Real-ESRGAN + rtl_sources.f
│   ├── tb/                                    # Testbench tb_esrgan_hw.sv, run_xsim_hw.py & fixture fix_5x3_r1
│   ├── pack_x2plus_hw.py                      # Tool đóng gói & verify INT8 -> x2plus_v4.bin
│   ├── model_abi.py / run_board.py            # Trình phân tích ABI & runner PYNQ trên board KV260
│   └── reference/                             # x2plus_int8_reference.zip & vector_01.npz
├── models/fp32/ & simulation/int8-reference/  # Mã nguồn mạng RRDBNet & script hiệu chuẩn INT8 PyTorch FX
├── Vivado/
│   ├── project/                               # Project Vivado 2025.2 đầy đủ (project.xpr, .srcs BD/XCI, wrapper, impl_2 .bit/.rpt)
│   ├── ip_repo_realesrgan_aes/
│   │   ├── realesrgan/                        # Packaged IP Real-ESRGAN rev 4
│   │   └── aes/                               # Packaged IP AES-256-GCM rev 1 (nguyên bản)
│   ├── bd/realesrgan_aes_soc.bd               # Bản sao Block Design gốc của SoC Dual-Clock
│   ├── hw_export/                             # realesrgan_aes_soc_wrapper.xsa & .hwh
│   ├── reports/                               # Báo cáo timing & utilization rev 4 sau route
│   ├── recreate_vivado_project.tcl            # Script 1-lệnh tái tạo Vivado project + BD
│   └── upgrade_and_build.tcl                  # Script build batch tự động .bit / .xsa / reports
└── kv260_sd_deploy/
    ├── petalinux_kieu1/                       # system-user.dtsi, build_petalinux_kieu1.sh, README_COPY_SD.md
    └── sd_card_root/                          # Nội dung chép thẳng lên thẻ microSD FAT32
        ├── BOOT.BIN, boot.scr, system.bit     # (+ image.ub từ gói Release v1.0.0)
        └── demo/                              # kv260_demo.py, hw_driver.py, hw_benchmark.py, cpu_int8_bench.c, pc_aes_tool.py, images/
```

## Tài liệu chi tiết

- **Hướng dẫn vận hành & phát triển từ A–Z**: [`docs/HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md`](docs/HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md)
- **Tài liệu bàn giao kỹ thuật SoC (`realesrgan_aes_soc`)**: [`docs/SOC_HANDOVER.md`](docs/SOC_HANDOVER.md)
- **Kiến trúc phần cứng SoC & Timing/Resource**: [`docs/KIEN_TRUC_HE_THONG_SOC.md`](docs/KIEN_TRUC_HE_THONG_SOC.md)
- **Đặc tả giao tiếp IP Real-ESRGAN ABI v4**: [`ip/realesrgan_x2plus/ABI.md`](ip/realesrgan_x2plus/ABI.md)
- **Kết quả đo đạc thực tế trên thẻ nhớ KV260**: [`benchmarks/kv260_sd_card_results/README.md`](benchmarks/kv260_sd_card_results/README.md)
- **Hướng dẫn chạy demo trên thẻ nhớ KV260**: [`kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md`](kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md)
