# Nikon Tether

Chụp bằng Nikon Z5II, ảnh tự bay qua Wi-Fi về máy tính và hiện ngay trên trình duyệt. Không cần cáp, không cần app của Nikon.

Người nhà xem cùng lúc qua một link album, trên điện thoại hay máy tính, ở trong nhà hay ở xa. Ảnh mới hiện ra trên trang của họ ngay khi máy ảnh gửi xong.

## Bạn cần

- Máy ảnh Nikon Z5II.
- Một máy tính Mac hoặc Windows, cùng Wi-Fi với máy ảnh.
- Python 3.10 trở lên. Mac: `brew install python` hoặc tải từ [python.org](https://www.python.org/downloads/). Windows: tải từ python.org và tích **Add python.exe to PATH**.

## Bắt đầu

**1. Chạy chương trình.** Bấm đúp `run.command` (Mac) hoặc `run.bat` (Windows).

- Script tự chọn bản Python phù hợp, tự cài thư viện ở lần đầu (cần internet, mất vài phút), rồi mở trình xem trong trình duyệt.
- Mac: nếu macOS chặn không cho mở, bấm chuột phải vào `run.command` > Open > Open. Chỉ cần làm một lần.
- Khi tường lửa hỏi có cho Python nhận kết nối không, chọn **Allow**.

**2. Cài máy ảnh.** Trình xem mở kèm cửa sổ **Cài máy ảnh**, trong đó có IP, cổng, tên đăng nhập và mật khẩu cần nhập. Trên Z5II:

1. Network menu > Connect to FTP server > Network settings > Create profile, chọn router Wi-Fi nhà bạn.
2. Nhập Server type **FTP**, Address là IP máy tính, Port **2121**, tắt Anonymous login, User và Password như trong cửa sổ, PASV mode **ON**, Destination folder `/`.
3. Lưu profile và kết nối.
4. Options > Auto upload **ON**, Upload RAW + JPEG as **JPEG only**.

**3. Chụp.** Ảnh hiện trên trình xem khoảng một giây sau khi máy ảnh gửi xong. Ảnh gốc được lưu nguyên vẹn trong thư mục bạn chọn.

**4. Chia sẻ cho người nhà (tùy chọn).** Bấm nút bánh răng trên trình xem, chọn **Chia sẻ album**, bật chia sẻ, rồi gửi link hoặc cho quét mã QR.

- Link **Trong nhà** dùng cho người cùng Wi-Fi.
- Link **Ở xa** đi qua Tailscale Funnel, miễn phí. Bạn cần cài Tailscale một lần trên máy tính. Người xem không cần cài gì.

Điện thoại không mở thẳng trình xem của máy tính được. Họ xem bằng link album.

## Làm được gì

- Xem từng ảnh hoặc xem lưới ảnh. Chuyển ảnh bằng phím, vuốt hoặc bấm. Phóng to, xem thông số chụp.
- Thả tim ảnh và lọc để chỉ xem ảnh đã thích. Mỗi người xem có danh sách riêng.
- Tải ảnh gốc về máy hoặc về điện thoại.
- Chia sẻ thêm bất kỳ thư mục ảnh nào thành album riêng, mỗi album một link. Album tắt tạm, đổi link hay xóa được bất cứ lúc nào.
- Trên máy tính chạy chương trình còn có thể đổi thư mục lưu ảnh, sửa cài đặt FTP và xóa ảnh vào Thùng rác.

## Đã thử tới đâu

- Đã thử với Z5II thật gửi ảnh về máy Mac, khi máy ảnh và máy tính cùng router Wi-Fi.
- Link ở xa qua Tailscale Funnel đã mở được từ Internet công cộng.
- Trình xem đã chạy kiểm tra tự động trên Safari của Mac, iPhone Simulator, Edge và Firefox.
- **Chưa thử:** Windows, điện thoại và iPad thật, Android, và các cách nối khi máy ảnh hoặc máy tính tự phát Wi-Fi.

Nikon ghi rằng FTP server của bên thứ ba không được hỗ trợ chính thức. Nếu máy ảnh không chịu kết nối, xem [docs/troubleshooting.md](docs/troubleshooting.md).

## Tài liệu

Mọi chi tiết nằm trong [docs](docs/README.md), mục lục đầy đủ ở đó. Các trang hay dùng:

- Cài đặt, các tùy chọn khi chạy: [setup.md](docs/setup.md).
- Cài máy ảnh, kể cả khi không có router: [camera.md](docs/camera.md).
- Dùng trình xem: [viewer.md](docs/viewer.md).
- Chia sẻ album và cài Tailscale: [sharing.md](docs/sharing.md).
- Khi có trục trặc: [troubleshooting.md](docs/troubleshooting.md).
- Trang quản trị trên máy tính: [admin.md](docs/admin.md).
- Cho người sửa mã nguồn: [architecture.md](docs/architecture.md) và [api.md](docs/api.md).
