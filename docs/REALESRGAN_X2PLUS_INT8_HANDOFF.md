# Bàn giao Real-ESRGAN x2plus INT8 cho KV260

> Ngôn ngữ: [English](REALESRGAN_X2PLUS_INT8_HANDOFF.en.md) | **Tiếng Việt**

Hợp đồng lượng tử hóa và bộ dữ liệu tham chiếu cho mô hình `RealESRGAN_x2plus` đầy đủ 23 khối RRDB (RGB vào, RGB ×2 ra) trên AMD Kria KV260.

## Phạm vi mô hình & Mục tiêu

- Kiến trúc: `RealESRGAN_x2plus` nguyên bản 23 khối RRDB (phóng ×2), lượng tử hóa sau huấn luyện sang INT8 đối xứng; ARM ghi `START` một lần mỗi job, PL tự chạy DMA và báo IRQ khi xong.
- Kích thước ROI: `112x76 -> 224x152` cho đối chiếu bit-exact (`vector_01.npz`) và `128x64 -> 256x128` cho mục tiêu triển khai chính.
- Dung lượng gói: `16,689,600` byte trọng số (INT8) + `54,284` byte bias (INT32 LE) trước đóng gói, tạo thành gói ABI v4 `16,821,328 B` (đã loại `92` phép nhân hằng `×1.0`).
- Chất lượng (7 ảnh): PSNR INT8 so với FP32 đạt `31.08 - 35.05 dB` trên 7 cảnh biển số/đường phố; hai biển `KC4Z3X` và `YG9X2G` đọc được bằng mắt (cảnh cổng tối thêm ít nhiễu so với FP32).
- Mốc so sánh: ~1,033 GMAC cho toàn khung `640x360` (~0.081 GMAC cho M4C16 ở ROI `128x64`).

## File tham chiếu & Tài liệu liên quan

| File | Công dụng |
|---|---|
| [`models/fp32/rrdbnet_arch.py`](../models/fp32/rrdbnet_arch.py) | Định nghĩa kiến trúc RRDBNet FP32 (23 khối RRDB). |
| [`simulation/int8-reference/run.py`](../simulation/int8-reference/run.py) | Hiệu chuẩn PTQ, chạy tham chiếu INT8 và xuất vector kiểm tra. |
| [`ip/realesrgan_x2plus/reference/x2plus_int8_reference.zip`](../ip/realesrgan_x2plus/reference/x2plus_int8_reference.zip) | Gói tham chiếu cố định (`graph.json`, `weights_i8.bin`, `bias_i32le.bin`). |
| [`ip/realesrgan_x2plus/reference/vector_01.npz`](../ip/realesrgan_x2plus/reference/vector_01.npz) | Vector kiểm tra bit-exact (`input_i8_nchw` `[1,3,76,112]`, `output` `[1,3,152,224]`). |
| [`KIEN_TRUC_HE_THONG_SOC.md`](KIEN_TRUC_HE_THONG_SOC.md) | Sơ đồ tích hợp SoC dual-clock trên KV260 và phân vùng DDR. |
| [`../ip/realesrgan_x2plus/ABI.md`](../ip/realesrgan_x2plus/ABI.md) | Định dạng gói nhị phân ABI v4, bản đồ workspace và thanh ghi AXI4-Lite. |

## Quy ước số học & Lịch toán tử

- Bố cục dữ liệu: Tensor NCHW và trọng số conv OIHW liên tục dùng signed INT8 đối xứng `[-127, 127]` (`zero_point = 0`); scale activation theo tensor, scale trọng số theo từng kênh đầu ra.
- Toán tử trong đồ thị: `351` conv, `279` LeakyReLU, `276` concat, `93` add, `2` upsample nearest ×2 và `1` pixel-unshuffle (`92` nhân hằng ở đồ thị chưa đóng gói).
- Tích lũy: Bias signed INT32 little-endian và bộ tích lũy INT32; cận trị tuyệt đối lớn nhất sau bias trên bộ trọng số đóng gói là `6,069,520`.
- Requantize: Trung gian signed 64-bit sau nhân hệ số kênh, dịch phải số học `28..30` bit với làm tròn nửa lên (đúng nửa về phía dương), sau đó bão hòa về `[-127, 127]`.
- Toán tử phần tử & padding: Add căn scale trước khi cộng và làm tròn; Concat căn scale từng đầu vào trước khi nối; chiều ảnh lẻ được đệm phản chiếu (reflect-pad) bên phải/dưới trước pixel-unshuffle và cắt bỏ sau khi phóng ×2.
- Bảng tra RGB: Manifest chứa bảng tra 256 mục `RGB UINT8 -> INT8` đầu vào và `INT8 -> RGB UINT8` đầu ra khớp `vector_01.npz` (`output_rgb_u8_hwc` `[152,224,3]`).

## Đóng gói & Kiểm chứng

Chạy tại thư mục gốc repo với PyTorch, NumPy và Pillow:

```powershell
python -X utf8 ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python -X utf8 ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
```

- `verify` kiểm tra tính nhất quán đồ thị/nhị phân và xác nhận `0/102,144` byte sai khác so với `vector_01.npz`.
- `pack` tạo gói `x2plus_v4.bin` (`16,821,328 B`) sẵn sàng nạp vào DDR từ PS.
