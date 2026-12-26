# Box Photo Collector (`box-photo-web`)

Web app nhẹ để tạo danh sách box (vd `A1..A10`) ở trang Admin và chia sẻ link cho bên kia chụp/tải ảnh lên — mỗi ảnh tự động đổi tên theo tên box (`A1.jpg`, `A2.jpg`, ..., ghi đè nếu gửi lại) và lưu trực tiếp vào thư mục `uploads/`.

## Tính năng chính
- **Trang Admin (`/admin`)**:
  - Tạo nhanh hàng loạt box theo dải (`prefix + start..end + suffix`, hỗ trợ đệm số 0) hoặc dán danh sách thủ công.
  - Tự động nhận diện link public từ `ngrok` (nếu đang chạy) để copy gửi cho bên kia.
  - Theo dõi tiến độ real-time (auto-refresh mỗi 3s), phóng to xem ảnh, xóa ảnh/xóa box.
  - Tick chọn từng box (hoặc chọn tất cả box có ảnh) để tải ảnh đã chọn (1 ảnh tải thẳng, ≥2 ảnh nén `.zip`) hoặc tải toàn bộ `.zip`.
  - Bảo vệ Admin: truy cập từ `localhost` vào thẳng; từ internet (qua ngrok) yêu cầu `admin_key` (`?key=...` hoặc header `X-Admin-Key`).
  - Nút bật/tắt Easter Eggs: `easter egg muahehehe` (chờ bên kia upload xong ảnh box cuối cùng sẽ tự bật popup) và `sigma worf` (bật popup ngay).
- **Trang Gửi ảnh (`/`)**:
  - Thiết kế mobile-first, tìm nhanh tên box, lọc `Tất cả / Chưa gửi / Đã gửi`.
  - Hỗ trợ chụp trực tiếp bằng camera hoặc chọn từ thư viện, có thanh tiến độ upload.
  - Mỗi box chỉ giữ **1 ảnh duy nhất**, tự động đổi tên theo tên box và xóa ảnh cũ nếu ghi đè.

## Chạy nhanh

### Cách 1: Dùng script khởi chạy (tự tạo `.venv`, chạy server + `ngrok` nếu có)
```bash
./start.sh
```
Hoặc đổi port:
```bash
PORT=8001 ./start.sh
```

### Cách 2: Chạy thủ công
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```

Sau đó mở:
- Trang Admin: `http://localhost:8000/admin`
- Trang gửi ảnh: `http://localhost:8000/`

## Cấu trúc project
```text
box-photo-web/
├── app.py              # FastAPI backend, quản lý box, upload, ZIP, easter eggs
├── start.sh            # Script khởi chạy uvicorn + ngrok
├── requirements.txt    # Python dependencies
├── static/
│   ├── index.html      # Giao diện gửi ảnh (mobile-first)
│   ├── admin.html      # Giao diện quản trị & tải ảnh
│   ├── style.css       # Stylesheet dùng chung
│   ├── easter-egg.jpg  # Ảnh easter egg muahehehe
│   └── sigma-worf.jpg  # Ảnh easter egg sigma worf
├── data/               # (gitignored) boxes.json & config.json (admin_key, trạng thái)
└── uploads/            # (gitignored) Ảnh đã nhận, đặt tên theo tên box
```

## API chính
| Method | Endpoint | Mô tả |
|---|---|---|
| `GET` | `/api/boxes` | Lấy danh sách box, tiến độ, trạng thái easter eggs |
| `POST` | `/api/boxes/{box_name}/upload` | Upload ảnh cho box (tự đổi tên & ghi đè) |
| `GET` | `/uploads/{filename}` | Xem/tải file ảnh (`?download=true`) |
| `GET` | `/api/status` | *(Admin)* Trạng thái thư mục, ngrok URL, admin key |
| `POST` | `/api/boxes/batch-range` | *(Admin)* Tạo loạt box theo khoảng số |
| `POST` | `/api/boxes/batch-list` | *(Admin)* Tạo box từ danh sách tên |
| `DELETE` | `/api/boxes/{box_name}/photo` | *(Admin)* Xóa ảnh của box (giữ lại box) |
| `DELETE` | `/api/boxes/{box_name}` | *(Admin)* Xóa box và ảnh |
| `DELETE` | `/api/boxes` | *(Admin)* Xóa toàn bộ box và ảnh |
| `GET` / `POST` | `/api/download-zip` | *(Admin)* Tải tất cả hoặc các box đã chọn dạng `.zip` |
| `POST` | `/api/easter-egg` | *(Admin)* Bật/tắt easter egg theo `id` (`muahehehe`, `sigma_worf`) |
