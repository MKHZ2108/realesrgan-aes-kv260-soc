# Hướng dẫn nhanh cho Kria KV260 (Thẻ microSD Kiểu 1)

## 1. Khởi động nhanh với 2 lệnh trên PuTTY (`Serial`, `115200` 8N1)

Sau khi cấp nguồn 12V cho KV260 và đăng nhập (`root` / `root` hoặc `petalinux` rồi `sudo su`):

```bash
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd   # (nếu lsblk báo mmcblk1p1 thì thay bằng mmcblk1p1)
sh /mnt/sd/demo/start.sh
```

Chương trình mở ngay **Menu tương tác `[0-6]`** trên PuTTY:
1. **`[1]` Board Health + Bit-Exact Self-Test**: Kiểm tra FPGA, clock `pl0`/`pl1`, `vector_01` (`102,144/102,144 B`, 0 sai khác) và `AES-256-GCM TC16`.
2. **`[2]` Run Single Image 4-Stage Pipeline**: Chọn 1 ảnh `.png` trong `demo/images/` (tùy chọn thử giả lập sửa 1-bit để kiểm chứng chặn AI) $\rightarrow$ chạy đủ 4 chặng và xuất `*_sr2x_decrypted.png`, `*_compare.png`, `*_sr2x.kvec`.
3. **`[3]` FPGA Tile Sweep Benchmark**: Quét kích thước tile trên FPGA qua ngưỡng `1.25 MiB` (40 × URAM288).
4. **`[4]` ARM CPU vs FPGA Speedup Benchmark**: Chạy đối chiếu INT8 bit-exact trên CPU ARM (`cpu_int8_bench.c` / NumPy) so với FPGA.
5. **`[5]` Batch Benchmark Images**: Đo nhanh N hoặc toàn bộ ảnh mẫu.
6. **`[6]` Decrypt & Verify `.kvec` on Board**: Giải mã trực tiếp file `.kvec` sang `.png` ngay trên KV260.

---

## 2. Cấu trúc thẻ nhớ microSD (Format **FAT32**)

Copy nguyên **5 mục** (`BOOT.BIN`, `image.ub`, `boot.scr`, `system.bit`, `demo/`) vào thư mục gốc thẻ nhớ FAT32 *(lưu ý tải thêm `image.ub` từ gói `kv260_sd_boot_v1.0.0.zip` trong GitHub Releases nếu chưa có sẵn)*:

```text
E:\  (Thẻ microSD - FAT32)
├── BOOT.BIN        (FSBL + PMUFW + Bitstream PL + U-Boot)
├── image.ub        (Linux Kernel 6.12 + Device Tree + Initramfs Python 3 + devmem2)
├── boot.scr        (Script tự nạp system.bit lên FPGA rồi boot image.ub)
├── system.bit      (Bitstream Dual-Clock Real-ESRGAN x2plus 200MHz + AES-256-GCM 100MHz)
└── demo\
    ├── start.sh             (Lệnh khởi chạy nhanh Menu CLI kv260_demo.py)
    ├── kv260_demo.py        (Ứng dụng Python hợp nhất Menu [0-6] & CLI)
    ├── hw_driver.py         (Driver Real-ESRGAN 0xA000_0000 + AES-256-GCM 0xA001_0000)
    ├── hw_benchmark.py      (Tile Sweep + ARM CPU vs FPGA Speedup Benchmark)
    ├── cpu_int8_bench.c     (C99/OpenMP INT8 reference inference trên CPU)
    ├── png_codec.py         (Giải mã/mã hóa PNG + Bicubic 2x thuần Python stdlib)
    ├── metrics.py           (Laplacian, Tenengrad, PSNR/SSIM, bit-exact, CSV)
    ├── x2plus_v4.bin        (Trọng số 23-RRDB INT8: 16,821,328 bytes)
    ├── vector_01_input.png / vector_01_golden.raw
    ├── images\              (16 ảnh mẫu 01_plate..16_small + CHUYEN_ANH_PNG.bat + DOWNSCALE_TILE.bat)
    └── output\              (Lưu *_sr2x.kvec, *_sr2x_decrypted.png, *_compare.png, bao_cao_so_lieu.txt)
```

Chi tiết lệnh chạy & công cụ chuẩn bị ảnh xem thêm tại [`../sd_card_root/demo/HUONG_DAN_CHAY.md`](../sd_card_root/demo/HUONG_DAN_CHAY.md).
