# DocExtract – Universal Searchable PDF Converter

> **Chuyển đổi tài liệu – Bảo toàn nguyên bản.**

DocExtract chuyển PDF, Word (DOC/DOCX), ảnh JPG/JPEG/PNG và TIFF thành **PDF có thể bôi đen, sao chép và tìm kiếm (Ctrl + F)**, đồng thời giữ tối đa nội dung, bố cục và hình thức của tài liệu gốc. Toàn bộ xử lý diễn ra **cục bộ**, bằng công nghệ **miễn phí – mã nguồn mở**, không gọi API AI trả phí và không gửi tài liệu cho bên thứ ba.

Phạm vi: *chỉ* chuyển đổi thành Searchable PDF (không có chatbot, RAG, vector DB, chunking hay xuất JSONL).

## 1. Cách hoạt động

| Đầu vào | Phương pháp |
|---|---|
| PDF đã có chữ tốt | Phân tích từng trang bằng PyMuPDF → **giữ nguyên byte của PDF, không OCR lại** |
| PDF scan | **PaddleOCR DBNet + VietOCR** (ưu tiên mặc định cho tiếng Việt, giữ đúng thứ tự đọc & chuẩn dấu) hoặc **OCRmyPDF + Tesseract** thêm lớp chữ trong suốt; ảnh gốc không bị thay thế |
| PDF hỗn hợp | Giữ trang chữ tốt; OCR trang scan; OCR **theo vùng ảnh** trong trang đã có chữ; trang có lớp chữ lỗi (ký tự `�`, PUA, `(cid:)`) được OCR lại |
| DOC / DOCX | LibreOffice Headless (không dùng python-docx) → kiểm tra lớp chữ → chỉ OCR vùng ảnh có chữ. Cảnh báo thiếu font / lệch số trang |
| JPG / JPEG / PNG | img2pdf (nhúng nguyên luồng ảnh, không nén lại, giữ tỷ lệ, khổ trang theo DPI) → OCR |
| TIFF 1 hoặc nhiều trang | Đọc đủ mọi trang, kiểm tra số trang → PDF → OCR |

**Công cụ OCR & chế độ:**
- **Tự động (`auto` – mặc định):** Ưu tiên **PaddleOCR + VietOCR** (tự cắt dòng dài theo khe từ, cắt sát lề mực, không cắt đôi bảng nhiều cột; chế độ *Cân bằng* dùng `vgg_seq2seq` kèm tự động đọc lại đoạn lặp/kém tin cậy bằng `vgg_transformer`; *Chính xác cao* dùng toàn bộ `vgg_transformer`) cho tài liệu tiếng Việt; dùng **OCRmyPDF + Tesseract** cho chế độ *Nhanh (Fast)* hoặc thuần tiếng Anh. Bạn cũng có thể chọn cố định `VietOCR` hoặc `Tesseract` trên giao diện.
- **Bảo toàn nguyên bản (mặc định bật):** Giữ nguyên ảnh và khổ trang gốc, không xoay/cắt/lọc/nén lại ảnh; chỉ bổ sung lớp văn bản Unicode NFC trong suốt (`render_mode=3`).

**Quality Validator** kiểm tra: mở được PDF, số trang, kích thước/hướng trang, trích xuất văn bản, tìm kiếm thử, Unicode tiếng Việt (NFC, ký tự lỗi), trang có thể bị bỏ sót, lớp chữ trùng lặp, so sánh hình ảnh trước/sau (render cùng DPI), độ tin cậy OCR từng vùng.

> **Lưu ý quan trọng:** độ tin cậy OCR *không* phải bằng chứng nội dung chính xác tuyệt đối. Với tài liệu pháp lý, hãy đối chiếu với bản gốc. Chuyển đổi tài liệu có **chữ ký số** làm mất hiệu lực xác thực (ứng dụng cảnh báo và yêu cầu xác nhận trước khi xử lý).

## 2. Cài đặt nhanh bằng Docker (khuyến nghị)

**Yêu cầu máy:** Windows 10/11, macOS hoặc Linux · RAM ≥ 8 GB · ổ đĩa trống ≥ 15 GB · **không cần card NVIDIA** (OCR chạy bằng CPU) · cần Internet ở **lần build đầu tiên**.

Chỉ cần cài 2 phần mềm: [Git](https://git-scm.com/downloads) và [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows: bật WSL2 backend). Không cần cài Python, Node, Tesseract hay LibreOffice – Docker tự lo hết.

### Windows (Docker Desktop hoặc WSL2)
1. Mở Docker Desktop và chờ đến khi báo *Engine running*.
2. Mở PowerShell:
   ```powershell
   git clone https://github.com/l-tkphu01/PDF-To-Text.git
   cd PDF-To-Text
   Copy-Item .env.example .env      # không bắt buộc, dùng để chỉnh cấu hình
   docker compose up --build -d
   ```
3. Mở <http://localhost:8000>.

Lần build đầu tải Tesseract, LibreOffice, `tessdata_fast`/`tessdata_best`, RapidOCR (PaddleOCR DBNet) và trọng số VietOCR (`vgg_seq2seq`, `vgg_transformer`) nên mất **khoảng 10–20 phút** (tùy mạng, image ~ vài GB); những lần sau chỉ mất vài giây và chạy hoàn toàn **offline**.

**Các lệnh thường dùng:**

| Việc cần làm | Lệnh |
|---|---|
| Tắt tool | `docker compose down` |
| Bật lại (không build lại) | `docker compose up -d` |
| Xem log khi lỗi | `docker compose logs -f` |
| Cập nhật bản mới từ GitHub | `git pull` rồi `docker compose up --build -d` |

**Máy mạnh:** mặc định container dùng 2 CPU / 4 GB RAM cho an toàn. Có thể tăng trong `.env`, ví dụ `DOCEXTRACT_CPUS=8` và `DOCEXTRACT_MEM=6g` (không đặt số CPU lớn hơn số luồng CPU của máy).

**Lỗi hay gặp:**
- `open //./pipe/dockerDesktopLinuxEngine` → Docker Desktop chưa bật.
- `port is already allocated` → cổng 8000 đang bị chiếm: đổi `"8000:8000"` thành `"8080:8000"` trong `docker-compose.yml` rồi mở <http://localhost:8080>.
- Build lỗi giữa chừng do mạng (`curl`/`pip` timeout) → chạy lại `docker compose up --build -d` (các bước đã xong được giữ trong cache).

### Linux VPS
```bash
sudo apt-get install -y docker.io docker-compose-plugin
cp .env.example .env
docker compose up --build -d
```
Đặt Nginx/Caddy làm reverse proxy HTTPS phía trước cổng 8000 (đặt `client_max_body_size` ≥ `MAX_UPLOAD_MB`). Không công khai cổng 8000 trực tiếp nếu không có xác thực ở lớp proxy.

Giới hạn tài nguyên nằm trong `docker-compose.yml` (`cpus`, `mem_limit`, `pids_limit`) và `.env` (`MAX_UPLOAD_MB`, `JOB_TIMEOUT_SECONDS`, `MAX_MEMORY_MB`...).

## 3. Chạy để phát triển (không Docker)

Yêu cầu: Python 3.11+, Node 20+, Tesseract (kèm `vie`, `eng`), Ghostscript, qpdf, (tùy chọn) unpaper, LibreOffice.

```bash
# Backend
cd backend
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export TESSDATA_BEST_DIR=/duong/dan/tessdata_best  # tùy chọn (thư mục cần có configs/, tessconfigs/, pdf.ttf của Tesseract)
uvicorn app.main:app --reload --port 8000

# Frontend (cửa sổ khác)
cd frontend
npm install
npm run dev        # http://localhost:5173 (proxy /api -> :8000)
```
Giao diện nhỏ hiển thị tình trạng Tesseract / tessdata_best / LibreOffice ở góc trên bên phải.

## 4. Kiểm thử

```bash
cd backend
pytest            # unit + integration; test cần Tesseract/LibreOffice tự bỏ qua nếu thiếu
```
Để chạy **toàn bộ** test (gồm OCR thật và Word) trong môi trường đầy đủ:
```bash
docker compose run --rm --entrypoint "" -w /app/backend docextract python -m pytest
```
Kiểm thử thực tế với văn bản pháp luật mẫu (cần Internet, tải tài liệu rồi chạy qua toàn bộ pipeline):
```bash
python scripts/real_world_test.py https://datafiles.chinhphu.vn/cpp/files/vbpq/2026/3/87-vbhn-vpqh.pdf
```
Các tình huống nên tự kiểm tra thêm bằng tài liệu của bạn: PDF scan tiếng Việt, PDF hỗn hợp, Word có bảng/ảnh/chú thích chân trang, JPG/PNG tiếng Việt, TIFF nhiều trang, scan chất lượng thấp (dùng High Accuracy).

## 5. Bảo mật

* Phát hiện định dạng theo **nội dung thực** (magic bytes), cảnh báo khi đuôi tệp không khớp; kiểm tra DOCX (zip bomb, macro).
* Tên tệp được làm sạch; tệp lưu bằng ID ngẫu nhiên → chống **path traversal**; tệp gốc **không bao giờ bị ghi đè**, có **SHA-256** và được kiểm tra lại sau chuyển đổi.
* Giới hạn dung lượng upload (stream), số trang, thời gian xử lý; mỗi mục chạy trong **tiến trình riêng** (spawn, nhóm tiến trình riêng, kill khi quá hạn).
* **SSRF**: chỉ http/https, cổng giới hạn, chặn IP nội bộ/loopback/link-local/metadata, kiểm tra lại IP ở **mỗi lần chuyển hướng**, kết nối tới đúng IP đã kiểm tra (chống DNS rebinding).
* LibreOffice chạy với profile tạm riêng, **macro bị vô hiệu**, không cập nhật liên kết ngoài; không thực thi nội dung nhúng.
* Tệp tạm xóa sau mỗi lần chuyển; tệp gốc/kết quả tự xóa sau `RETENTION_HOURS`.
* Không vượt qua PDF bị đặt mật khẩu: hệ thống từ chối và báo rõ.
* Chưa có đăng nhập: nếu triển khai công khai, hãy thêm xác thực ở reverse proxy.

## 6. Giấy phép các thành phần

| Thành phần | Giấy phép |
|---|---|
| RapidOCR / PaddleOCR PP-OCRv4 DBNet | Apache-2.0 |
| VietOCR | MIT |
| PyTorch (CPU) | BSD-3-Clause |
| Tesseract, tessdata_fast/best | Apache-2.0 |
| OCRmyPDF | MPL-2.0 |
| PyMuPDF | **AGPL-3.0** (hoặc thương mại) – nếu cung cấp DocExtract như dịch vụ mạng cho người khác, phải công bố mã nguồn theo AGPL |
| img2pdf | LGPL-3.0 |
| Pillow | HPND |
| LibreOffice | MPL-2.0 |
| Ghostscript (OCRmyPDF) | AGPL-3.0 |
| FastAPI, React, Vite, Tailwind, Lucide | MIT / ISC |
| PDF.js | Apache-2.0 |
| Liberation, Carlito, Caladea, DejaVu, Noto fonts | OFL / GPL+exception |

Font Microsoft (Times New Roman, Calibri, Arial…) là phần mềm độc quyền nên **không** đi kèm; ứng dụng dùng font tương thích số đo (Liberation, Carlito, Caladea) và cảnh báo khi thiếu font. Muốn bố cục Word khớp tuyệt đối, hãy cài đúng font của tài liệu vào container (`/usr/local/share/fonts`).

## 7. Cấu trúc thư mục

```
backend/app/services/  document_detector · pdf_analyzer · pdf_converter · word_converter
                       image_converter · tiff_converter · ocr_engine · vietocr_engine
                       quality_validator · file_manager · url_fetcher · pipeline · runner
backend/app/api/       REST API (upload, URL, jobs, tải kết quả, ZIP)
frontend/              React + TypeScript + Vite + Tailwind + PDF.js
storage/               originals · converted · temp
```

## 8. Giới hạn đã biết

* Trang PDF bị xoay (`/Rotate`≠0) có vùng ảnh cần OCR riêng sẽ được cảnh báo và bỏ qua OCR theo vùng.
* OCR theo vùng dùng bố cục một khối văn bản (Tesseract PSM mặc định); bảng phức tạp trong ảnh có thể cần kiểm tra thủ công.
* `.doc` cũ không đối chiếu được danh sách font/số trang khai báo.
* Trạng thái tác vụ lưu trong bộ nhớ: khởi động lại máy chủ sẽ mất danh sách tác vụ đang chạy (tệp gốc vẫn còn).
