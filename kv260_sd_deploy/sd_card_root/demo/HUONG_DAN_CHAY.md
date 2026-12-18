# Hướng dẫn chạy Demo KV260

> Ngôn ngữ: [English](RUN_GUIDE.en.md) | **Tiếng Việt**

## Luồng xử lý 4 chặng trên board
Đầu vào là ảnh `.png` trong `demo/images/` (gồm 16 ảnh mẫu mặc định và ảnh tự thêm).
1. Stage 1 (`PNG -> SW AES enc -> HW AES dec @ 0xA001_0000`): Mã hóa phần mềm kèm Nonce ngẫu nhiên, sau đó IP AES phần cứng giải mã và kiểm tra GMAC Tag (sai 1 bit sẽ chặn bước AI).
2. Stage 2 (`Real-ESRGAN FPGA @ 0xA000_0000 -> DDR zeroize`): Chạy suy luận x2plus INT8 (352 lớp), rồi xóa trắng vùng đệm rõ trong DDR.
3. Stage 3 (`HW AES enc -> output/*_sr2x.kvec`): IP AES mã hóa ảnh kết quả kèm GMAC Tag (`*_sr2x.kvec`, `*_aes_encrypted.png`).
4. Stage 4 (`SW AES dec -> output/*_sr2x_decrypted.png`): Giải mã về ảnh PNG để mở xem trực tiếp.

## 1. Khởi động UART & Menu [0-6]
Kết nối PuTTY Serial (`115200` 8N1), đăng nhập (`petalinux` rồi `sudo su`, hoặc `root`):

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

- `[1]` Board Health + Bit-Exact Self-Test: Kiểm tra FPGA, clock `pl0`/`pl1`, `vector_01` (`102,144/102,144 B`) và AES-256-GCM TC16.
- `[2]` Run Single Image 4-Stage Pipeline: Chọn 1 ảnh `.png`, tùy chọn giả lập lỗi 1-bit (`[y/N]`), xuất ảnh đầu ra và thông số phần cứng.
- `[3]` FPGA Tile Sweep Benchmark: Quét kích thước tile (`64x64..256x256`, 5 tile nhanh hoặc 11 tile đầy đủ) qua ngưỡng `1.25 MiB` URAM.
- `[4]` ARM CPU vs FPGA Speedup Benchmark: Chạy INT8 trên Cortex-A53 (`cpu_int8_bench.c` / NumPy), đối chiếu bit-exact và tính Speedup.
- `[5]` Batch Benchmark Images: Đo `N` hoặc toàn bộ ảnh trong `demo/images/`, in bảng tổng hợp phần cứng và AES-256-GCM.
- `[6]` Decrypt & Verify .kvec on Board: Giải mã `.kvec` về PNG trên board (có tùy chọn test sai khóa 1-bit).
- `[0]` Exit: Thoát chương trình.

Kết quả tự động lưu trong `demo/output/` (`bao_cao_so_lieu.txt`, `hw_tile_sweep_benchmark.{txt,csv,json}`, `hw_cpu_speedup_benchmark.{txt,csv,json}`). Tháo thẻ an toàn trước khi tắt nguồn:

```sh
umount /mnt/sd && poweroff
```

## 2. Công cụ chuẩn bị ảnh trên Windows (`demo/images/`)
- `CHUYEN_ANH_PNG.bat`: Chép ảnh (`.jpg`/`.bmp`/`.webp`) vào `demo/images/` và nhấp đúp để đổi sang PNG giữ nguyên độ phân giải (ảnh gốc chuyển vào `_originals/`).
- `DOWNSCALE_TILE.bat`: Nhấp đúp hoặc kéo-thả ảnh để thu nhỏ theo số tile mục tiêu (`8, 6, 3, 2, 1` hoặc kích thước tùy chọn) trước khi chạy mục `[2]`.

## 3. Chạy trực tiếp qua CLI

```sh
python3 /mnt/sd/demo/kv260_demo.py --mode selftest
python3 /mnt/sd/demo/kv260_demo.py --mode image --source 1
python3 /mnt/sd/demo/kv260_demo.py --mode sweep --tiles 64x64,112x76,128x128,160x160,256x256
python3 /mnt/sd/demo/kv260_demo.py --mode cpu --cpu-tiles 112x76 --cpu-rrdb 23 --cpu-threads 4
python3 /mnt/sd/demo/kv260_demo.py --mode bench --limit 3
python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --source 1
python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --wrong-key --source 1
```
