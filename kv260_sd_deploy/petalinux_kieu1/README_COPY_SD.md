# Hướng dẫn nhanh Kria KV260 (Thẻ microSD Kiểu 1)

> Ngôn ngữ: [English](README_COPY_SD.en.md) | **Tiếng Việt**

## 1. Khởi động nhanh trên PuTTY (Serial `115200` 8N1)
Cấp nguồn 12V cho KV260, đăng nhập (`root` / `root` hoặc `petalinux` rồi `sudo su`), sau đó chạy 2 lệnh:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd   # đổi sang mmcblk1p1 nếu lsblk báo khác
sh /mnt/sd/demo/start.sh
```

Menu tương tác `[1-6]` (`0` để thoát):
- `[1]` Board Health + Bit-Exact Self-Test: Kiểm tra FPGA, clock `pl0`/`pl1`, `vector_01` (`102,144/102,144 B`) và AES-256-GCM TC16.
- `[2]` Run Single Image 4-Stage Pipeline: Chọn ảnh `.png`, tùy chọn giả lập lỗi 1-bit, chạy 4 chặng và xuất ảnh kết quả + `.kvec`.
- `[3]` FPGA Tile Sweep Benchmark: Quét kích thước tile qua ngưỡng `1.25 MiB` (40 x URAM288).
- `[4]` ARM CPU vs FPGA Speedup Benchmark: Chạy đối chiếu INT8 bit-exact trên CPU ARM so với FPGA.
- `[5]` Batch Benchmark Images: Đo `N` hoặc toàn bộ ảnh mẫu trong `demo/images/`.
- `[6]` Decrypt & Verify .kvec on Board: Giải mã `.kvec` sang `.png` ngay trên KV260.

## 2. Cấu trúc gốc thẻ nhớ microSD (FAT32)
Chép 5 mục sau vào thư mục gốc thẻ microSD FAT32 (tải `image.ub` từ gói `kv260_sd_boot_v1.0.0.zip` trong GitHub Release `v1.0.0` nếu chưa có):

```text
<SD_ROOT>/
├── BOOT.BIN     (FSBL + PMUFW + Bitstream PL + U-Boot)
├── image.ub     (Linux Kernel 6.12 + Device Tree + Initramfs Python 3 + devmem2)
├── boot.scr     (Tự nạp system.bit lên FPGA và boot image.ub)
├── system.bit   (Bitstream Real-ESRGAN x2plus 200 MHz + AES-256-GCM 100 MHz)
└── demo/        (start.sh, kv260_demo.py, driver/benchmark, x2plus_v4.bin, images/, output/)
```

Xem chi tiết lệnh CLI và công cụ chuẩn bị ảnh tại [HUONG_DAN_CHAY.md](../sd_card_root/demo/HUONG_DAN_CHAY.md).
