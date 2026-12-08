# Hướng dẫn nhanh cho Kria KV260 (Thẻ microSD Kiểu 1)

## 1. Khởi động nhanh chỉ với 2 lệnh (khuyên dùng)

Sau khi cấp nguồn 12V cho KV260, mở **PuTTY** (`Serial`, `115200` 8N1) và đăng nhập tài khoản **`root`** / mật khẩu **`root`**, bạn chỉ cần gõ đúng **2 bước**:

```bash
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd   # (nếu lsblk báo mmcblk1p1 thì thay bằng mmcblk1p1)
sh /mnt/sd/demo/start.sh
```

Sau đó mở trình duyệt (Chrome/Edge) trên laptop (đã nối dây LAN với KV260, đặt IP tĩnh laptop `192.168.137.1`, Subnet `255.255.255.0`) vào địa chỉ:

👉 **`http://192.168.137.2:8080`**

Tất cả các chế độ đã gom thành nút bấm trực quan trên Web (tiếng Việt):
1. **🔍 Khoanh vùng phóng to (ROI Zoom)** *(mặc định)*: Chọn ảnh toàn cảnh có hình thu nhỏ → bấm vùng mẫu hoặc kéo chuột khoanh trực tiếp lên ảnh → chọn **2×** hoặc **4×** → xem so sánh **Bicubic (Mờ)** vs **Real-ESRGAN FPGA (Nét)**.
2. **🖼️ So sánh cả ảnh**: Chọn trực tiếp từng ảnh trong `demo/images/` để đo tốc độ, độ nét, hoặc bấm thử tấn công giả mạo 1-bit AES-256-GCM.
3. **🎬 Xử lý Video**: Chạy thử các chuỗi frame 360p / 240p trực tiếp.

*(Nếu muốn chạy Menu chữ trên PuTTY thay vì Web: `python3 /mnt/sd/demo/kv260_demo.py`)*

---

## 2. Cấu trúc thẻ nhớ microSD (Format **FAT32**)

Copy nguyên **5 mục** trong `kv260_sd_deploy\sd_card_root\` vào thư mục gốc thẻ nhớ FAT32:

```text
E:\  (Thẻ microSD - FAT32)
├── BOOT.BIN        (FSBL + PMUFW + Bitstream PL + U-Boot)
├── image.ub        (Linux Kernel 6.12 + Device Tree + Initramfs Python 3.12 + devmem2)
├── boot.scr        (Script tự nạp system.bit lên FPGA rồi boot image.ub)
├── system.bit      (Bitstream Dual-Clock Real-ESRGAN x2plus 200MHz + AES-256-GCM 100MHz)
└── demo\
    ├── start.sh             (Lệnh khởi chạy nhanh Web Dashboard + tự gán IP 192.168.137.2)
    ├── kv260_demo.py        (Ứng dụng Python hợp nhất CLI + Web Dashboard)
    ├── hw_driver.py         (Driver Real-ESRGAN 0xA000_0000 + AES-256-GCM 0xA001_0000)
    ├── png_codec.py         (Giải mã/mã hóa PNG + Bicubic 2x thuần Python stdlib)
    ├── metrics.py           (Laplacian Sharpness, Tenengrad Edge, PSNR/SSIM, CSV)
    ├── x2plus_v4.bin        (Trọng số 23-RRDB INT8: 16,821,328 bytes)
    ├── vector_01_input.png / vector_01_golden.raw
    ├── scenes\              (6 ảnh toàn cảnh rộng + scenes.json cho chế độ Khoanh vùng ROI Zoom)
    ├── images\              (16 ảnh test đa dạng + mẫu xinntao/Real-ESRGAN)
    ├── videos\              (3 chuỗi video frame-folder PNG 360p & 240p)
    └── output\              (Lưu ảnh so sánh *_compare.png và benchmark.csv)
```

---

## 3. Tự thay / thêm ảnh mới — KHÔNG cần build lại (Có thể tắt VMware Ubuntu)

* **Thêm ảnh toàn cảnh để khoanh vùng (ROI Zoom)**: Tắt mạch, cắm thẻ SD vào Windows, chép thêm ảnh `.png` vào `demo\scenes\`.
* **Thêm ảnh đơn**: Chép thêm ảnh `.png` vào `demo\images\`.
* **Thêm video mới**: Tạo thư mục con trong `demo\videos\<ten_clip>\` và chép các frame `frame_000.png`, `frame_001.png`, ...

Không cần đụng tới 4 file boot (`BOOT.BIN`, `image.ub`, `boot.scr`, `system.bit`) và **không cần mở lại VMware Ubuntu**.
