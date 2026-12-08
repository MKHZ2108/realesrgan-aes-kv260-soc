# Bàn giao Real-ESRGAN x2plus INT8 cho KV260

Cập nhật 26/11/2026. Tham chiếu đóng gói cho hệ thống Kria KV260.

## Quyết định đã chốt

- Mô hình chính là **Real-ESRGAN x2plus nguyên bản**, RGB vào, RGB ra, phóng ×2. Dùng checkpoint đã huấn luyện và lượng tử hóa sau huấn luyện trên PC. X2plus là kiến trúc RRDB 23 khối.
- Giai đoạn đầu chạy **một vùng ảnh**, lấy **128×64 → 256×128** làm kích thước mục tiêu. Mẫu kiểm tra đã lưu có kích thước **112×76 → 224×152** và là mẫu nên dùng để đối chiếu đầu ra trước.
- Yêu cầu xuyên suốt là **ARM gửi một `START` mỗi job**. PL tự đọc DDR, chạy toàn bộ các lớp, ghi ảnh kết quả rồi phát IRQ. ARM có thể nạp gói ở lúc khởi tạo và chuyển địa chỉ ảnh, bảng lệnh, đầu ra ở lúc giao việc. Lịch đọc/ghi từng tầng do PL điều khiển.
- Chất lượng ưu tiên là đọc **đúng ký tự biển số và chữ nhỏ**. Khi cần so ảnh, dùng **7 trường hợp khác nhau** và giữ cả ảnh bicubic để thấy lợi ích thực tế. M4C16 là mốc so sánh của đồ án.
- RRDB rút gọn 0,76 MB và CNN ×2 8/12 lớp là cấu hình từng cân nhắc. Chúng chưa có checkpoint hay kết quả xác nhận và hiện không phải mô hình chính.

## Đã hoàn thành và các file cần mở

| File | Công dụng |
|---|---|
| [RealESRGAN_x2plus.pth](../work/so-sanh-mo-hinh/real-sr-x2-comparison/RealESRGAN_x2plus.pth) | Checkpoint FP32 gốc. |
| [run.py](../work/realesrgan/realesrgan-x2-int8/run.py) | Hiệu chuẩn, chạy tham chiếu INT8, xuất gói, tạo ảnh và mẫu kiểm tra. |
| [x2plus_int8_reference.zip](../ip/realesrgan_x2plus/reference/x2plus_int8_reference.zip) | Gói tham chiếu gồm `graph.json`, `weights_i8.bin` và `bias_i32le.bin`. |
| [vector_01.npz](../ip/realesrgan_x2plus/reference/vector_01.npz) | Tensor mẫu để đối chiếu đầu vào và đầu ra RTL. |
| [results.json](../work/realesrgan/realesrgan-x2-int8/results.json) | Kích thước từng ảnh, padding, sai khác FP32–INT8 và số byte trọng số/bias. |

Gói chứa **16.689.600 byte trọng số INT8** và **54.284 byte bias INT32**, chưa tính bảng mô tả. Đã kiểm tra danh sách toán tử, thứ tự phụ thuộc, offset trong hai file nhị phân, CRC của ZIP, kiểu/kích thước tensor mẫu và khả năng mở cả 7 ảnh. Một điểm ảnh đầu ra của conv đầu tiên đã được đối chiếu bằng tích vô hướng số nguyên trực tiếp. Toàn bộ dữ liệu này là **tham chiếu trên PC**. Đối chiếu RTL và thử trên KV260 là phần việc tiếp theo.

### Kết quả 7 ảnh

Hai biển có nhãn `KC4Z3X` và `YG9X2G` vẫn đọc được bằng mắt trên bản INT8. Mẫu cổng tối có thêm nhiễu so với FP32. PSNR INT8 so với **chính đầu ra FP32** trên 7 ảnh nằm trong khoảng **31,08–35,05 dB**. Đây là thước đo hai đầu ra khác nhau bao nhiêu. Kiểm tra tỷ lệ đọc đúng trên bộ ảnh có nhãn lớn hơn vẫn cần thực hiện.

- [Biển số nhỏ KC4Z3X](../work/realesrgan/realesrgan-x2-int8/01-bien-so-rat-xa.png)
- [Biển số góc xiên YG9X2G](../work/realesrgan/realesrgan-x2-int8/02-bien-so-goc-xien.png)
- [Biển hiệu trong video](../work/realesrgan/realesrgan-x2-int8/03-bien-hieu-video.png)
- [Biển tên đường](../work/realesrgan/realesrgan-x2-int8/04-ten-duong.png)
- [Cổng ban đêm](../work/realesrgan/realesrgan-x2-int8/05-cong-dem.png)
- [Tường và hàng rào nhòe](../work/realesrgan/realesrgan-x2-int8/06-tuong-xa.png)
- [Vách đá ở xa](../work/realesrgan/realesrgan-x2-int8/07-bo-vach-da.png)

## Quy ước số học của bản tham chiếu

- Tensor dùng NCHW. Trọng số conv lưu liên tục theo OIHW. Offset trong manifest tính bằng byte. Trọng số và activation dùng signed INT8, khoảng **[−127, 127]**, zero-point bằng 0. Scale activation theo từng tensor và scale trọng số theo từng kênh đầu ra. Bias là signed INT32 little-endian.
- Mỗi toán tử có `inputs`, `output` và tham số của nó trong `graph.json`. Mỗi conv có shape, padding, offset trọng số/bias, hệ số nhân theo kênh và số bit dịch. Toàn bộ lịch hiện có **351 conv, 279 LeakyReLU, 276 concat, 93 add, 92 nhân hằng, 2 upsample nearest và 1 pixel-unshuffle**.
- Tích lũy conv theo miền INT32. Cận trị tuyệt đối lớn nhất đã tính từ trọng số/bias đóng gói là **6.069.520**. Chương trình PC dùng binary64 làm vật mang cho phép tích chập số nguyên, rồi đưa tổng trở lại miền số nguyên để requantize. Đây là cách tạo đầu ra tham chiếu, còn thực thi phần MAC trên FPGA dùng số nguyên.
- Sau phép nhân hệ số, tham chiếu dùng trung gian signed 64 bit và số dịch theo toán tử, hiện từ **28 đến 30 bit**. Quy tắc là cộng nửa đơn vị trước khi dịch phải số học, trường hợp đúng nửa làm tròn về phía dương, rồi bão hòa về **[−127, 127]**. Add căn scale rồi cộng trước vòng làm tròn. Concat căn scale từng đầu vào trước khi nối.
- Manifest có bảng tra đổi RGB UINT8 sang INT8 và đổi tensor kết quả về RGB UINT8. Trong `vector_01.npz`, `input_i8_nchw` có shape `[1,3,76,112]`, `output_i8_nchw` có shape `[1,3,152,224]` và `output_rgb_u8_hwc` có shape `[152,224,3]`.
- Khi chiều ảnh lẻ, chương trình đệm phản chiếu bên phải hoặc dưới cho chẵn trước pixel-unshuffle và cắt phần đệm sau khi phóng ×2. Biển tên đường rộng 227 pixel đã kiểm tra trường hợp này.
- **Chốt hợp đồng số học trước khi viết post-process.** Tham chiếu hiện dùng hệ số có thể tới 31 bit trị tuyệt đối. [post_process.sv](../rtl/post_process.sv) dùng hệ số 16 bit, giới hạn tổng sau bias về signed 27 bit và có thứ tự bão hòa/kích hoạt riêng. Nếu chọn hệ số hẹp hơn hoặc ghép các toán tử, cần cập nhật tham chiếu, tạo lại vector và kiểm tra lại 7 ảnh trước khi dùng để đối chiếu.

## Kiến trúc và triển khai

Xem [kiến trúc SoC KV260](KIEN_TRUC_HE_THONG_SOC.md) và [ABI Real-ESRGAN v4](../ip/realesrgan_x2plus/ABI.md) để xem sơ đồ tích hợp, lịch song song và kết quả triển khai 200 MHz thực tế. Hai số đối chiếu bổ sung: M4C16 cần khoảng 0,081 GMAC cho ROI 128×64; x2plus cần khoảng 1.033 GMAC cho toàn khung 640×360.

## Đóng gói & đối chiếu lại trên PC

Sử dụng gói tham chiếu đi kèm sẵn tại `ip/realesrgan_x2plus/reference/` (`x2plus_int8_reference.zip`, `vector_01.npz`) cùng PyTorch, NumPy và Pillow:

```powershell
python -X utf8 ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python -X utf8 ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
```
