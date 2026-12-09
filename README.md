# Real-ESRGAN x2plus INT8 (200 MHz) + AES-256-GCM (100 MHz) Secure SoC on AMD Kria KV260

Hệ thống tăng tốc siêu phân giải ảnh/video **Real-ESRGAN x2plus INT8** kết hợp bảo mật **AES-256-GCM** đầu-cuối (End-to-End Hardware Security Pipeline) triển khai trên **AMD Kria KV260 (`xck26-sfvc784-2LV-c`)** bằng **Vivado 2025.2** và **PetaLinux 2025.2**.

Repo này chứa **đầy đủ mọi thành phần cần thiết** để bạn có thể:
1. **Chạy thử Demo ngay trên PC** (Web Dashboard + CLI + AES Tool, thuần Python 3 chuẩn — không cần kit KV260).
2. **Nạp thẻ microSD chạy thật trên Kria KV260** (sẵn `BOOT.BIN`, `image.ub`, `boot.scr`, `system.bit`, `demo/`).
3. **Xem kiến trúc, mô phỏng RTL bằng Vivado XSim** và **tái tạo toàn bộ project Vivado / chỉnh sửa RTL / build lại Bitstream** từ con số 0.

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
  2. **Stage 2 (`R_ESRGAN_ACCELERATOR @ 200 MHz`)**: Chạy tuần tự toàn bộ 23 khối RRDB (`352` lớp Conv 3×3 INT8, `1.088` DSP48E2, `48` URAM288 nội bộ), phóng đại RGB888 ×2 bit-exact (`0/102.144` byte sai khác), sau đó **xóa trắng (zeroize 4 KB-aligned)** buffer bản rõ trong DDR.
  3. **Stage 3 (`aes_final_ip_0 @ 100 MHz`)**: IP AES phần cứng mã hóa lại ảnh ×2 kèm GMAC Tag thành `*_sr2x.kvec` + ảnh nhiễu `*_aes_encrypted.png`.
  4. **Stage 4 (`Board SW AES-256-GCM Decrypt`)**: Giải mã `*_sr2x.kvec` trực tiếp thành ảnh rõ nét `*_sr2x_decrypted.png` và tự động ghi log đo đạc vào `demo/output/bao_cao_so_lieu.txt`.

---

## Kết quả Implementation Post-Route (Vivado 2025.2 — `impl_2`)

| Chỉ tiêu | Kết quả đạt được | Chi tiết |
|---|---:|---|
| **Timing `clk_pl_0` (`100 MHz`)** | **`WNS = +2.348 ns`** | `0` lỗi trên `48,990` endpoints (`WHS = +0.012 ns`) |
| **Timing `clk_pl_1` (`200 MHz`)** | **`WNS = +0.262 ns`** | `0` lỗi trên `292,811` endpoints (`WHS = +0.014 ns`) |
| **CLB LUTs** | `51,455 / 117,120` (**`43.93%`**) | `R_ESRGAN`: `32,174` · `AES`: `12,358` · `axi_smc`: `6,898` |
| **CLB Flip-Flops** | `56,808 / 234,240` (**`24.25%`**) | `0` Latch · `R_ESRGAN`: `38,116` · `AES`: `7,843` |
| **Block RAM Tiles** | `40 / 144` (**`27.78%`**) | `32 RAMB36 + 16 RAMB18` (Weight & Output tiles) |
| **UltraRAM (`URAM288`)** | `48 / 64` (**`75.00%`**) | Activation RAM + `LOCAL_WORKSPACE_BYTES = 1.31 MB` |
| **DSP48E2** | `1,088 / 1,248` (**`87.18%`**) | `1,024` MAC Array + `64` Requant/LeakyReLU |

---

## Bắt đầu nhanh (Quickstart)

### 1. Chạy Demo Web Dashboard ngay trên PC (Offline Simulator, ~5 giây)

```powershell
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode web --port 8080
```

Mở trình duyệt tại **`http://localhost:8080`** để dùng các tab **Khoanh vùng phóng to (ROI Zoom 2×/4×)**, **So sánh cả ảnh** và **Xử lý Video**. Hoặc kiểm tra bit-exact ngay trên terminal:

```powershell
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest
```

### 2. Chạy trên Board AMD Kria KV260 (Thẻ microSD FAT32)

Copy các mục trong [`kv260_sd_deploy/sd_card_root/`](kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`) và tải thêm `image.ub` (hoặc toàn bộ gói `kv260_sd_boot_v1.0.0.zip`) từ mục [**GitHub Releases (`v1.0.0`)**](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) vào thư mục gốc thẻ microSD FAT32, cắm vào KV260, mở Serial PuTTY (`115200 8N1`) và chạy:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd

# Chạy ảnh theo số ngắn 1..16 (hoặc tên ngắn) qua đủ 4 chặng bảo mật
python3 /mnt/sd/demo/kv260_demo.py --mode image --source 1

# Hoặc mở Web Dashboard qua LAN
sh /mnt/sd/demo/start.sh
```

`start.sh` tự động nhận card mạng (`end0`/`eth0`), xin IP động qua DHCP router (`udhcpc`) hoặc tự gán IP tĩnh fallback **`192.168.137.2:8080`** khi cắm dây LAN trực tiếp laptop (`192.168.137.1`).

### 3. Tái tạo Vivado Project, Xem Sơ đồ khối & Build Bitstream (Vivado 2025.2)

> **Lưu ý trên Windows**: Do giới hạn đường dẫn 260 ký tự của Vivado trên Windows, nên đặt thư mục repo ở đường dẫn ngắn (ví dụ `D:\realesrgan-aes-kv260-soc` hoặc `C:\src\realesrgan-aes-kv260-soc`, dưới ~70 ký tự) trước khi chạy Vivado.

```powershell
# Tái tạo project + Block Design hoàn chỉnh từ thư mục gốc repo (0 phụ thuộc ngoài)
vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl

# Mở Vivado GUI để xem / chỉnh sửa Block Design
vivado Vivado/project/project.xpr

# Hoặc chạy nâng cấp IP Real-ESRGAN + tổng hợp + route + xuất Bitstream/XSA/Reports tự động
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
├── docs/
│   ├── HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md    # Hướng dẫn chi tiết PC Demo, KV260, Vivado & PetaLinux
│   ├── KIEN_TRUC_HE_THONG_SOC.md              # Chi tiết Dual-Clock SoC, AXI Map, Pipeline & Timing
│   └── REALESRGAN_X2PLUS_INT8_HANDOFF.md      # Quy ước số học INT8 & benchmark tham chiếu
├── ip/realesrgan_x2plus/
│   ├── ABI.md                                 # Đặc tả thanh ghi CSR, ABI v4 & kiểm chứng XSim
│   ├── rtl/                                   # 11 file RTL sạch của IP Real-ESRGAN + rtl_sources.f
│   ├── tb/                                    # Testbench tb_esrgan_hw.sv, run_xsim_hw.py & fixture fix_5x3_r1
│   ├── pack_x2plus_hw.py                      # Tool đóng gói & verify INT8 -> x2plus_v4.bin
│   └── reference/                             # x2plus_int8_reference.zip & vector_01.npz
├── Vivado/
│   ├── ip_repo_realesrgan_aes/
│   │   ├── realesrgan/                        # Packaged IP Real-ESRGAN rev 4
│   │   └── aes/                               # Packaged IP AES-256-GCM rev 1 (nguyên bản)
│   ├── bd/realesrgan_aes_soc.bd               # Block Design gốc của SoC Dual-Clock
│   ├── hw_export/                             # realesrgan_aes_soc_wrapper.xsa & .hwh
│   ├── reports/                               # Báo cáo timing & utilization rev 4 sau route
│   ├── recreate_vivado_project.tcl            # Script 1-lệnh tạo lại Vivado project + BD
│   └── upgrade_and_build.tcl                  # Script build batch tự động .bit / .xsa / reports
└── kv260_sd_deploy/
    ├── petalinux_kieu1/                       # system-user.dtsi & build_petalinux_kieu1.sh
    └── sd_card_root/                          # Nội dung chép thẳng lên thẻ microSD FAT32
        ├── BOOT.BIN, boot.scr, system.bit     # (+ image.ub từ gói Release v1.0.0)
        └── demo/                              # kv260_demo.py, hw_driver.py, pc_aes_tool.py, ảnh & video mẫu
```

## Tài liệu chi tiết

- **Hướng dẫn vận hành & phát triển từ A–Z**: [`docs/HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md`](docs/HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md)
- **Kiến trúc phần cứng SoC & Timing/Resource**: [`docs/KIEN_TRUC_HE_THONG_SOC.md`](docs/KIEN_TRUC_HE_THONG_SOC.md)
- **Đặc tả giao tiếp IP Real-ESRGAN ABI v4**: [`ip/realesrgan_x2plus/ABI.md`](ip/realesrgan_x2plus/ABI.md)
- **Hướng dẫn nhanh trên thẻ nhớ KV260**: [`kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md`](kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md)
